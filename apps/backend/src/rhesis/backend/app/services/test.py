import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import (
    DEFAULT_BATCH_SIZE,
    ERROR_BULK_CREATE_FAILED,
    EntityType,
)
from rhesis.backend.app.crud import prompt as prompt_crud
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.models.test import test_test_set_association
from rhesis.backend.app.models.user import User
from rhesis.backend.app.schemas.validators import resolve_test_type
from rhesis.backend.app.utils.crud_utils import (
    get_item_detail,
    get_or_create_entity,
    get_or_create_status,
    get_or_create_type_lookup,
)
from rhesis.backend.app.utils.database_exceptions import ItemDeletedException
from rhesis.backend.app.utils.foreign_refs import validate_foreign_references
from rhesis.backend.app.utils.query_utils import QueryBuilder
from rhesis.backend.app.utils.user_model_utils import build_model_or_raise
from rhesis.backend.app.utils.uuid_utils import (
    ensure_owner_id,
    sanitize_uuid_field,
    validate_uuid_parameters,
)

logger = logging.getLogger(__name__)


class TestSetInaccessibleError(LookupError):
    """Referenced test set is missing or belongs to another organization.

    Raised by bulk_create_tests when a test_set_id cannot be resolved
    within the caller's organization, instead of silently creating
    unassociated tests. Routers map this to 404 via their existing
    "not found" error handling.
    """


class _BulkEntityCache:
    """
    In-memory cache for entity lookups during bulk operations.

    Dramatically reduces database round-trips when creating many tests
    with the same topic/requirement/category (common in Garak imports).

    Usage:
        cache = _BulkEntityCache()
        topic = cache.get_or_create_topic(db, name, defaults, org_id, user_id)
    """

    def __init__(self):
        self.topics: Dict[str, models.Topic] = {}
        self.requirements: Dict[str, models.Requirement] = {}
        self.categories: Dict[str, models.Category] = {}
        self.statuses: Dict[tuple, models.Status] = {}
        self.type_lookups: Dict[tuple, models.TypeLookup] = {}

    def get_or_create_topic(
        self,
        db: Session,
        name: str,
        defaults: Dict,
        organization_id: str,
        user_id: str,
    ) -> models.Topic:
        """Get or create a topic, using cache if available."""
        cache_key = name
        if cache_key in self.topics:
            return self.topics[cache_key]

        # Cache miss - use existing get_or_create_entity logic
        topic = _create_entity_with_status_uncached(
            db=db,
            model=models.Topic,
            name=name,
            defaults=defaults,
            entity_type=EntityType.TOPIC,
            organization_id=organization_id,
            user_id=user_id,
        )
        self.topics[cache_key] = topic
        return topic

    def get_or_create_requirement(
        self,
        db: Session,
        name: str,
        defaults: Dict,
        organization_id: str,
        user_id: str,
    ) -> models.Requirement:
        """Get or create a requirement, using cache if available."""
        cache_key = name.strip().lower()
        if cache_key in self.requirements:
            return self.requirements[cache_key]

        # "Correct API limits" must reuse "Correct API Limits", or the tests get a new
        # requirement with no metrics and are never judged.
        requirement = (
            QueryBuilder(db, models.Requirement)
            .with_organization_filter(organization_id)
            .with_visibility_filter(user_id)
            .with_custom_filter(
                lambda q: q.filter(func.lower(models.Requirement.name) == cache_key).order_by(
                    models.Requirement.created_at
                )
            )
            .first()
        ) or _create_entity_with_status_uncached(
            db=db,
            model=models.Requirement,
            name=name,
            defaults=defaults,
            entity_type=EntityType.REQUIREMENT,
            organization_id=organization_id,
            user_id=user_id,
        )
        self.requirements[cache_key] = requirement
        return requirement

    def get_or_create_category(
        self,
        db: Session,
        name: str,
        defaults: Dict,
        organization_id: str,
        user_id: str,
    ) -> models.Category:
        """Get or create a category, using cache if available."""
        cache_key = name
        if cache_key in self.categories:
            return self.categories[cache_key]

        category = _create_entity_with_status_uncached(
            db=db,
            model=models.Category,
            name=name,
            defaults=defaults,
            entity_type=EntityType.CATEGORY,
            organization_id=organization_id,
            user_id=user_id,
        )
        self.categories[cache_key] = category
        return category

    def get_or_create_status(
        self,
        db: Session,
        name: str,
        entity_type: EntityType,
        organization_id: str,
        user_id: str,
    ) -> models.Status:
        """Get or create a status, using cache if available."""
        cache_key = (name, entity_type.value if hasattr(entity_type, "value") else entity_type)
        if cache_key in self.statuses:
            return self.statuses[cache_key]

        status = get_or_create_status(
            db=db,
            name=name,
            entity_type=entity_type,
            organization_id=organization_id,
            user_id=user_id,
        )
        self.statuses[cache_key] = status
        return status

    def get_or_create_type_lookup(
        self,
        db: Session,
        type_name: str,
        type_value: str,
        organization_id: str,
        user_id: str,
    ) -> models.TypeLookup:
        """Get or create a type lookup, using cache if available."""
        cache_key = (type_name, type_value)
        if cache_key in self.type_lookups:
            return self.type_lookups[cache_key]

        type_lookup = get_or_create_type_lookup(
            db=db,
            type_name=type_name,
            type_value=type_value,
            organization_id=organization_id,
            user_id=user_id,
        )
        self.type_lookups[cache_key] = type_lookup
        return type_lookup


def load_defaults():
    """Load default values from bulk_defaults.json"""
    defaults_path = Path(__file__).parent / "bulk_defaults.json"
    with open(defaults_path) as f:
        return json.load(f)


def _validate_test_set(
    db: Session, test_set_id: str, organization_id: str | None = None, user_id: str | None = None
) -> tuple[models.TestSet | None, Dict[str, Any] | None]:
    """Validate test set exists and return it or error response."""
    try:
        test_set = get_item_detail(
            db, models.TestSet, test_set_id, organization_id=organization_id, user_id=user_id
        )
    except ItemDeletedException:
        return None, {
            "success": False,
            "total_tests": 0,
            "message": f"Test set with ID {test_set_id} has been deleted",
        }
    if not test_set:
        return None, {
            "success": False,
            "total_tests": 0,
            "message": f"Test set with ID {test_set_id} not found or not accessible",
        }
    return test_set, None


def _categorize_test_ids(
    db: Session, test_ids: List[str], test_set_id: str, organization_id: str
) -> tuple[set[str], set[str], set[str]]:
    """
    Categorize test IDs into existing, missing, and already associated.
    Returns (existing_test_ids, missing_test_ids, already_associated_ids)
    """
    # Convert input test_ids to a set of strings
    test_id_set = {str(id_).lower() for id_ in test_ids}

    # Find existing tests AND ensure they belong to the organization (SECURITY CRITICAL)
    from uuid import UUID

    existing_tests = (
        db.query(models.Test)
        .filter(models.Test.id.in_(test_ids), models.Test.organization_id == UUID(organization_id))
        .all()
    )
    existing_test_ids = {str(test.id).lower() for test in existing_tests}
    missing_test_ids = test_id_set - existing_test_ids

    # Find already associated tests
    already_associated = db.execute(
        test_test_set_association.select().where(
            test_test_set_association.c.test_set_id == test_set_id,
            test_test_set_association.c.test_id.in_(
                list(existing_test_ids)
            ),  # Only check among existing tests
            test_test_set_association.c.organization_id == organization_id,
        )
    ).fetchall()
    already_associated_ids = {str(assoc.test_id).lower() for assoc in already_associated}

    return existing_test_ids, missing_test_ids, already_associated_ids


def _build_response_message(
    new_associations: int, missing_count: int, already_associated_count: int
) -> str:
    """Build a response message based on association results.

    Args:
        new_associations: Number of new associations created
        missing_count: Number of test IDs that don't exist
        already_associated_count: Number of tests already associated

    Returns:
        A descriptive message based on the combination of counts
    """
    total = new_associations + missing_count + already_associated_count

    # Case: All tests were successfully associated
    if new_associations == total and missing_count == 0 and already_associated_count == 0:
        plural = "s" if new_associations != 1 else ""
        return f"Successfully associated {new_associations} new test{plural}."

    # Case: All tests were missing
    if missing_count == total and new_associations == 0 and already_associated_count == 0:
        plural = "s" if missing_count != 1 else ""
        return f"No tests were associated. All {missing_count} test{plural} could not be found."

    # Case: All tests were already associated
    if already_associated_count == total and new_associations == 0 and missing_count == 0:
        plural = "s" if already_associated_count != 1 else ""
        return (
            f"No new tests were associated. All {already_associated_count} "
            f"test{plural} were already associated."
        )

    # Mixed cases
    parts = []

    if new_associations > 0:
        plural = "s" if new_associations != 1 else ""
        parts.append(f"Successfully associated {new_associations} new test{plural}")

    if already_associated_count > 0:
        verb = "s were" if already_associated_count != 1 else " was"
        parts.append(f"{already_associated_count} test{verb} already associated")

    if missing_count > 0:
        parts.append(f"{missing_count} test{'s' if missing_count != 1 else ''} could not be found")

    # Join the parts with appropriate punctuation
    if len(parts) == 1:
        return f"{parts[0]}."
    elif len(parts) == 2:
        return f"{parts[0]} and {parts[1]}."
    else:
        return f"{', '.join(parts[:-1])}, and {parts[-1]}."


def bulk_create_test_set_associations(
    db: Session,
    test_ids: List[str],
    test_set_id: str,
    organization_id: str,
    user_id: str,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> Dict[str, Any]:
    """
    Bulk create associations between tests and a test set in batches.
    Handles validation of test IDs and existing associations.
    """
    # First validate the test set exists AND belongs to organization (SECURITY CRITICAL)
    test_set, error_response = _validate_test_set(db, test_set_id, organization_id, user_id)
    if error_response:
        return error_response

    # Categorize the test IDs
    existing_test_ids, missing_test_ids, already_associated_ids = _categorize_test_ids(
        db=db, test_ids=test_ids, test_set_id=test_set_id, organization_id=organization_id
    )

    # Calculate tests to be associated (existing tests that aren't already associated)
    to_associate = existing_test_ids - already_associated_ids

    # Create new associations in batches
    new_associations_count = 0
    if to_associate:
        for i in range(0, len(to_associate), batch_size):
            batch = list(to_associate)[i : i + batch_size]
            linked = test_set_crud.add_tests_to_test_set(
                db, test_set_id, batch, organization_id, user_id
            )
            new_associations_count += len(linked)
            db.flush()

    message = _build_response_message(
        new_associations=new_associations_count,
        missing_count=len(missing_test_ids),
        already_associated_count=len(already_associated_ids),
    )

    # Set success to False if no new associations were created
    success = new_associations_count > 0

    return {
        "success": success,
        "total_tests": len(test_ids),
        "message": message,
        "metadata": {
            "new_associations": new_associations_count,
            "existing_associations": len(already_associated_ids),
            "invalid_associations": len(missing_test_ids),
            "existing_test_ids": list(existing_test_ids),
            "invalid_test_ids": list(missing_test_ids),
        },
    }


def _create_entity_with_status_uncached(
    db: Session,
    model: Any,
    name: str,
    defaults: Dict,
    entity_type: EntityType,
    organization_id: str,
    user_id: str,
    **extra_fields,
) -> Any:
    """Helper to create an entity with a status (no caching)."""
    # Get the string value from EntityType enum and convert to lowercase
    entity_type_str = entity_type.value.lower()

    # Prepare base entity data
    entity_data = {
        "name": name,
        "organization_id": organization_id,
        "user_id": user_id,
        **extra_fields,
    }

    # Only add status_id if the model has a status_id field
    if hasattr(model, "status_id"):
        status = get_or_create_status(
            db=db,
            name=defaults[entity_type_str]["status"],
            entity_type=EntityType.GENERAL,
            organization_id=organization_id,
            user_id=user_id,
        )
        entity_data["status_id"] = status.id

    return get_or_create_entity(
        db=db,
        model=model,
        entity_data=entity_data,
        organization_id=organization_id,
        user_id=user_id,
    )


def create_entity_with_status(
    db: Session,
    model: Any,
    name: str,
    defaults: Dict,
    entity_type: EntityType,
    organization_id: str,
    user_id: str,
    cache: _BulkEntityCache = None,
    **extra_fields,
) -> Any:
    """
    Helper to create an entity with a status.

    Args:
        cache: Optional _BulkEntityCache for caching lookups in bulk operations.
               When provided, dramatically reduces DB round-trips for repeated values.
    """
    # Use cache if provided and entity type is cacheable
    if cache is not None:
        if model == models.Topic:
            return cache.get_or_create_topic(db, name, defaults, organization_id, user_id)
        elif model == models.Requirement:
            return cache.get_or_create_requirement(db, name, defaults, organization_id, user_id)
        elif model == models.Category:
            return cache.get_or_create_category(db, name, defaults, organization_id, user_id)

    # Fall back to uncached version
    return _create_entity_with_status_uncached(
        db=db,
        model=model,
        name=name,
        defaults=defaults,
        entity_type=entity_type,
        organization_id=organization_id,
        user_id=user_id,
        **extra_fields,
    )


def resolve_test_entity_names(
    db: Session,
    test_data: Dict[str, Any],
    organization_id: str,
    user_id: str,
    is_create: bool = True,
) -> Dict[str, Any]:
    """Resolve string name fields to entity IDs for single-test create/update.

    Handles the same name-resolution that the bulk endpoint does:
    - ``category``, ``topic``, ``requirement`` → ``*_id`` via get-or-create
    - ``prompt`` (dict) → ``prompt_id`` via :func:`create_prompt`
    - ``test_type`` (string) → ``test_type_id`` via get-or-create TypeLookup

    String names take precedence only when the corresponding ``_id`` field
    is not already set.

    Args:
        is_create: When True (default), auto-detects and defaults
            ``test_type_id`` if not provided. When False (updates),
            only resolves ``test_type`` if explicitly included in the
            payload to avoid overwriting the existing value.

    Returns the mutated *test_data* dict.
    """
    defaults = load_defaults()

    # Resolve category / topic / requirement names → _id
    entity_mapping = [
        ("category", models.Category, EntityType.CATEGORY),
        ("topic", models.Topic, EntityType.TOPIC),
        ("requirement", models.Requirement, EntityType.REQUIREMENT),
    ]
    for field, model_cls, entity_type in entity_mapping:
        name = test_data.pop(field, None)
        if name and not test_data.get(f"{field}_id"):
            entity = _create_entity_with_status_uncached(
                db=db,
                model=model_cls,
                name=name,
                defaults=defaults,
                entity_type=entity_type,
                organization_id=organization_id,
                user_id=user_id,
            )
            test_data[f"{field}_id"] = entity.id

    # Resolve prompt dict → prompt_id (single-turn tests)
    prompt_data = test_data.pop("prompt", None)
    if prompt_data and not test_data.get("prompt_id"):
        prompt = create_prompt(
            db=db,
            prompt_data=prompt_data,
            defaults=defaults,
            organization_id=organization_id,
            user_id=user_id,
        )
        if prompt:
            test_data["prompt_id"] = prompt.id

    # Resolve test_type string → test_type_id
    # On create: auto-detect from content if not explicitly provided
    # On update: only resolve if test_type was explicitly included
    test_type_value = test_data.pop("test_type", None)
    if is_create and not test_type_value and not test_data.get("test_type_id"):
        # Auto-detect from content, matching bulk endpoint logic
        test_config = test_data.get("test_configuration")
        if test_config and isinstance(test_config, dict) and "goal" in test_config:
            test_type_value = "Multi-Turn"
        elif test_data.get("prompt_id"):
            test_type_value = "Single-Turn"
        else:
            test_type_value = defaults["test"]["test_type"]
    if test_type_value and not test_data.get("test_type_id"):
        test_type = get_or_create_type_lookup(
            db=db,
            type_name="TestType",
            type_value=test_type_value,
            organization_id=organization_id,
            user_id=user_id,
        )
        test_data["test_type_id"] = test_type.id

    return test_data


def prepare_test_data(
    test_data: Dict[str, Any] | schemas.TestData, defaults: Dict
) -> Dict[str, Any]:
    """Convert and prepare test data for processing"""
    if hasattr(test_data, "model_dump"):
        data = test_data.model_dump()
    else:
        data = test_data.copy()

    # Sanitize UUID fields - convert empty strings to None
    for key, value in list(data.items()):
        if key.endswith("_id"):
            data[key] = sanitize_uuid_field(value)

    return data


def create_prompt(
    db: Session,
    prompt_data: Dict,
    defaults: Dict,
    organization_id: str,
    user_id: str,
    cache: Optional["_BulkEntityCache"] = None,
    skip_duplicate_check: bool = False,
) -> models.Prompt:
    """Create a prompt with its associated entities.

    Args:
        cache: Optional bulk-entity cache. When provided, the prompt's status
            lookup is cached across calls instead of re-querying the DB for
            every prompt (dramatically fewer round-trips for bulk imports,
            e.g. Garak).
        skip_duplicate_check: When True, skip the SELECT that looks for an
            existing Prompt with identical content before creating one. Bulk
            imports (e.g. Garak) always create fresh, unique prompt content,
            so that lookup never hits and is wasted work.
    """
    # Multi-turn tests don't have prompts, return None
    if not prompt_data:
        return None

    if hasattr(prompt_data, "model_dump"):
        prompt_data = prompt_data.model_dump()

    if cache is not None:
        status = cache.get_or_create_status(
            db=db,
            name=defaults["prompt"]["status"],
            entity_type=EntityType.GENERAL,
            organization_id=organization_id,
            user_id=user_id,
        )
    else:
        status = get_or_create_status(
            db=db,
            name=defaults["prompt"]["status"],
            entity_type=EntityType.GENERAL,
            organization_id=organization_id,
            user_id=user_id,
        )

    entity_data = {
        **prompt_data,
        "organization_id": organization_id,
        "user_id": user_id,
        "status_id": status.id,
        "language_code": prompt_data.get("language_code", defaults["prompt"]["language_code"]),
        "expected_response": prompt_data.get("expected_response"),
    }

    if skip_duplicate_check:
        # These callers are building a whole test set at once, so the prompt is staged
        # for bulk_create_tests to flush with its batch. Writing it here cost two round
        # trips per test, one to insert it and one to read it back.
        return prompt_crud.stage_prompt(
            db=db,
            prompt_data=entity_data,
            organization_id=organization_id,
            user_id=user_id,
        )

    return get_or_create_entity(
        db=db,
        model=models.Prompt,
        entity_data=entity_data,
        organization_id=organization_id,
        user_id=user_id,
    )


def _flush_pending(
    db: Session,
    pending_tests: List[models.Test],
    pending_prompts: List[models.Prompt],
    created_test_ids: List[str],
) -> None:
    """Write one batch of staged rows, collect the test ids, and free the objects.

    One flush for the whole batch is one INSERT statement per table.
    """
    db.flush()
    for test in pending_tests:
        created_test_ids.append(str(test.id))
        db.expunge(test)
    for prompt in pending_prompts:
        db.expunge(prompt)
    pending_tests.clear()
    pending_prompts.clear()


def bulk_create_tests(
    db: Session,
    tests_data: List[Dict[str, Any] | schemas.TestData],
    organization_id: str,
    user_id: str,
    test_set_id: str | None = None,
    test_type_value: str | None = None,
    flush_interval: int = 100,
    skip_prompt_dedup: bool = False,
) -> List[str]:
    """Bulk create tests from a list of test data dictionaries or TestData objects.

    Uses a flush+expunge pattern to keep ORM memory bounded while maintaining
    a single atomic transaction. Every ``flush_interval`` tests the newly
    created Test objects are flushed (to assign IDs) and then expunged from
    the identity map so they no longer consume memory. Cached entities
    (topics, requirements, categories, statuses) remain attached to the session.

    Args:
        db: Database session
        tests_data: List of test data
        organization_id: Organization ID
        user_id: User ID
        test_set_id: Optional test set ID
        test_type_value: Optional test type value (e.g., "Single-Turn", "Multi-Turn")
        flush_interval: Number of tests between flush+expunge cycles (default 100)
        skip_prompt_dedup: Passed through to ``create_prompt`` — skip the
            duplicate-content SELECT when the caller knows prompt content is
            always unique (e.g. bulk Garak imports).

    Returns:
        List of created test ID strings.
    """
    # Validate input UUIDs
    validation_error = validate_uuid_parameters(organization_id, user_id, test_set_id)
    if validation_error:
        error_msg = validation_error
        logger.error(error_msg)
        raise Exception(ERROR_BULK_CREATE_FAILED.format(entity="tests", error=error_msg))

    created_test_ids: List[str] = []
    # ORM objects staged in the current flush interval, written and then dropped from
    # the session together so a large import holds one batch at a time.
    _pending_tests: List[models.Test] = []
    _pending_prompts: List[models.Prompt] = []
    defaults = load_defaults()

    # When tests are created directly into an existing test set, the
    # database row's type is authoritative, even if the caller also passed a
    # test_type_value. It also supplies the parent fallback used by the
    # schema validator for bulk test-set creation.
    enforced_set_type = None
    if test_set_id:
        db_test_set = (
            db.query(models.TestSet)
            # test_set_type is read right below, so load it with the row
            # rather than lazily -- appending to a set is the batching path,
            # and tests there run under the no-implicit-lazy-load trip-wire.
            .options(joinedload(models.TestSet.test_set_type))
            .filter(
                models.TestSet.id == test_set_id,
                models.TestSet.organization_id == organization_id,
            )
            .first()
        )
        if db_test_set is None:
            raise TestSetInaccessibleError(
                f"Test set with ID {test_set_id} not found or not accessible"
            )
        if db_test_set.test_set_type is not None:
            enforced_set_type = db_test_set.test_set_type.type_value
            test_type_value = enforced_set_type
    if enforced_set_type is None:
        enforced_set_type = test_type_value

    # Create cache for entity lookups - dramatically reduces DB round-trips
    # when many tests share the same topic/requirement/category (common in Garak imports)
    cache = _BulkEntityCache()

    try:
        # Cache the test status (used for all tests)
        test_status = cache.get_or_create_status(
            db=db,
            name=defaults["test"]["status"],
            entity_type=EntityType.TEST,
            organization_id=organization_id,
            user_id=user_id,
        )

        for i, test_data in enumerate(tests_data):
            test_data_dict = prepare_test_data(test_data, defaults)

            # Determine test type for this specific test. The precedence is
            # shared with TestSetBulkCreate validation so the two cannot drift.
            type_value_to_use = resolve_test_type(
                test_data_dict,
                test_set_type=test_type_value,
                default_test_type=defaults["test"]["test_type"],
            )
            if enforced_set_type is not None and type_value_to_use != enforced_set_type:
                raise ValueError(
                    f"test[{i}] resolves to '{type_value_to_use}', which does not match "
                    f"target test set type '{enforced_set_type}'; set test_type on the test "
                    "or split it into a matching test set."
                )
            test_data_dict.pop("test_type", None)

            # Get or create test type for this specific test (cached)
            test_type = cache.get_or_create_type_lookup(
                db=db,
                type_name="TestType",
                type_value=type_value_to_use,
                organization_id=organization_id,
                user_id=user_id,
            )

            prompt_data = test_data_dict.pop("prompt", {})

            # Create prompt only for single-turn tests (when prompt_data is provided)
            # Multi-turn tests don't use prompts - they use test_configuration
            prompt = None
            if prompt_data:
                prompt = create_prompt(
                    db=db,
                    prompt_data=prompt_data,
                    defaults=defaults,
                    organization_id=organization_id,
                    user_id=user_id,
                    cache=cache,
                    skip_duplicate_check=skip_prompt_dedup,
                )
                # Only staged prompts. A deduped one is already written and may be
                # shared with a later test, so it has to stay in the session.
                if prompt is not None and skip_prompt_dedup:
                    _pending_prompts.append(prompt)

            # Create topic, requirement, and category (with caching for bulk operations)
            topic = create_entity_with_status(
                db=db,
                model=models.Topic,
                name=test_data_dict.pop("topic"),
                defaults=defaults,
                entity_type=EntityType.TOPIC,
                organization_id=organization_id,
                user_id=user_id,
                cache=cache,
            )

            requirement_name = test_data_dict.pop("requirement", None)
            requirement = (
                create_entity_with_status(
                    db=db,
                    model=models.Requirement,
                    name=requirement_name,
                    defaults=defaults,
                    entity_type=EntityType.REQUIREMENT,
                    organization_id=organization_id,
                    user_id=user_id,
                    cache=cache,
                )
                if requirement_name
                else None
            )

            category = create_entity_with_status(
                db=db,
                model=models.Category,
                name=test_data_dict.pop("category"),
                defaults=defaults,
                entity_type=EntityType.CATEGORY,
                organization_id=organization_id,
                user_id=user_id,
                cache=cache,
            )

            # Create test with improved owner_id handling
            assignee_id = sanitize_uuid_field(test_data_dict.pop("assignee_id", None))
            owner_id = ensure_owner_id(test_data_dict.pop("owner_id", None), user_id)

            # Extract source_id from metadata if present
            # Note: SDK uses "metadata" but DB uses "test_metadata"
            source_id = None
            metadata_dict = test_data_dict.get("metadata") or test_data_dict.get("test_metadata")

            if isinstance(metadata_dict, dict):
                source_id = metadata_dict.get("_source_id")
                if source_id:
                    # Remove it from metadata before storing
                    if "metadata" in test_data_dict and isinstance(
                        test_data_dict["metadata"], dict
                    ):
                        test_data_dict["metadata"] = {
                            k: v for k, v in test_data_dict["metadata"].items() if k != "_source_id"
                        }
                    if "test_metadata" in test_data_dict and isinstance(
                        test_data_dict["test_metadata"], dict
                    ):
                        test_data_dict["test_metadata"] = {
                            k: v
                            for k, v in test_data_dict["test_metadata"].items()
                            if k != "_source_id"
                        }

            test_params = {
                "prompt_id": prompt.id if prompt else None,  # None for multi-turn tests
                "test_type_id": test_type.id,
                "topic_id": topic.id,
                "requirement_id": requirement.id if requirement else None,
                "category_id": category.id,
                "status_id": test_status.id
                if not test_data_dict.get("status")
                else get_or_create_status(
                    db=db,
                    name=test_data_dict.pop("status"),
                    entity_type=EntityType.TEST,
                    organization_id=organization_id,
                    user_id=user_id,
                ).id,
                "user_id": user_id,
                "organization_id": organization_id,
                "priority": test_data_dict.pop("priority", defaults["test"]["priority"]),
                "test_configuration": test_data_dict.pop(
                    "test_configuration", defaults["test"]["test_configuration"]
                ),
                "assignee_id": assignee_id,
                "owner_id": owner_id,
                "source_id": sanitize_uuid_field(source_id) if source_id else None,
            }

            # Clean any remaining UUID fields from the test data dict
            for key, value in list(test_data_dict.items()):
                if key.endswith("_id"):
                    test_data_dict[key] = sanitize_uuid_field(value)
            # Add any remaining fields from test_data_dict that weren't explicitly handled
            remaining_fields = {k: v for k, v in test_data_dict.items() if k not in test_params}
            test_params.update(remaining_fields)

            # Map "metadata" to "test_metadata" (SDK uses "metadata" but DB uses "test_metadata")
            if "metadata" in test_params and "test_metadata" not in test_params:
                test_params["test_metadata"] = test_params.pop("metadata")

            # stage_test skips create_item, so check the caller-supplied ids here.
            validate_foreign_references(db, models.Test, test_params, organization_id, user_id)

            try:
                _pending_tests.append(test_crud.stage_test(db, test_params, prompt))
            except Exception as model_error:
                logger.error(
                    "bulk_create_tests - Failed to create Test model for test %s: %s",
                    i + 1,
                    model_error,
                )
                logger.error(
                    "bulk_create_tests - Test parameters that caused error: %s", test_params
                )
                raise

            # Flush+expunge cycle: every flush_interval tests, flush to
            # assign IDs then expunge the Test objects to free memory.
            # The transaction is NOT committed -- full rollback on failure.
            if len(_pending_tests) >= flush_interval:
                _flush_pending(db, _pending_tests, _pending_prompts, created_test_ids)

        # Flush any remaining tests in the last partial batch
        if _pending_tests:
            _flush_pending(db, _pending_tests, _pending_prompts, created_test_ids)

        # Create test set associations AFTER all tests are created
        if test_set_id and created_test_ids:
            bulk_create_test_set_associations(
                db=db,
                test_ids=created_test_ids,
                test_set_id=test_set_id,
                organization_id=organization_id,
                user_id=user_id,
            )
            from rhesis.backend.app.services.test_set import (
                update_test_set_attributes,
            )

            update_test_set_attributes(
                db=db,
                test_set_id=test_set_id,
                organization_id=organization_id,
                user_id=user_id,
            )

        # Transaction commit/rollback is handled by the session context manager
        return created_test_ids

    except ValueError:
        # The type-mismatch guard raises ValueError with an actionable
        # message; propagate it as a client error instead of the generic
        # 500 wrapper below.
        raise
    except Exception as e:
        error_msg = str(e)
        logger.error(f"Failed to create tests: {error_msg}", exc_info=True)

        # Provide more specific error messages for common UUID issues
        if "invalid input syntax for type uuid" in error_msg.lower():
            if '""' in error_msg or "empty string" in error_msg.lower():
                error_msg = (
                    "Invalid UUID format: Empty string provided where UUID expected. "
                    "Check assignee_id and owner_id fields."
                )
            else:
                error_msg = f"Invalid UUID format in test data: {error_msg}"

        raise Exception(f"Failed to create tests: {error_msg}") from e


def create_test_set_associations(
    db: Session, test_set_id: str, test_ids: List[str], organization_id: str, user_id: str
) -> Dict[str, Any]:
    """
    Associate multiple tests with a test set, handling transactions and business logic.

    Args:
        db: Database session
        test_set_id: ID of the test set to associate with
        test_ids: List of test IDs to associate
        organization_id: Organization ID for the associations
        user_id: User ID creating the associations

    Returns:
        Dict containing:
        - success: Boolean indicating if the operation was successful
        - total_tests: Total number of test IDs provided
        - message: Detailed message about the operation result
        - metadata: Dictionary containing detailed information about the operation
    """
    # Transaction management is handled by the session context manager

    try:
        # Verify test set exists AND belongs to organization (SECURITY CRITICAL)
        _, error_response = _validate_test_set(db, test_set_id, organization_id, user_id)
        if error_response:
            return {
                **error_response,
                "metadata": {
                    "new_associations": 0,
                    "existing_associations": 0,
                    "invalid_associations": 0,
                    "existing_test_ids": [],
                    "invalid_test_ids": [],
                },
            }

        # Create associations in bulk
        result = bulk_create_test_set_associations(
            db=db,
            test_ids=test_ids,
            test_set_id=test_set_id,
            organization_id=organization_id,
            user_id=user_id,
        )

        # Update test set attributes if any new associations were created
        if result.get("metadata", {}).get("new_associations", 0) > 0:
            from rhesis.backend.app.services.test_set import update_test_set_attributes

            update_test_set_attributes(
                db=db,
                test_set_id=test_set_id,
                organization_id=organization_id,
                user_id=user_id,
            )

        # Transaction commit/rollback is handled by the session context manager

        return result

    except IntegrityError as e:
        logger.warning("Associating tests with test set %s failed: %s", test_set_id, e)
        return {
            "success": False,
            "total_tests": 0,
            "message": "One or more tests are already associated with this test set.",
            "metadata": {
                "new_associations": 0,
                "existing_associations": 0,
                "invalid_associations": 0,
                "existing_test_ids": [],
                "invalid_test_ids": [],
            },
        }
    except Exception:
        logger.exception("Associating tests with test set %s failed", test_set_id)
        return {
            "success": False,
            "total_tests": 0,
            "message": "An error occurred while associating tests.",
            "metadata": {
                "new_associations": 0,
                "existing_associations": 0,
                "invalid_associations": 0,
                "existing_test_ids": [],
                "invalid_test_ids": [],
            },
        }


def remove_test_set_associations(
    db: Session, test_set_id: str, test_ids: List[str], organization_id: str, user_id: str
) -> Dict[str, Any]:
    """
    Remove associations between tests and a test set.

    Args:
        db: Database session
        test_set_id: ID of the test set to remove associations from
        test_ids: List of test IDs to disassociate
        organization_id: Organization ID for the associations
        user_id: User ID performing the disassociation

    Returns:
        Dict containing:
        - success: Boolean indicating if the operation was successful
        - total_tests: Total number of test IDs provided
        - removed_associations: Number of associations removed
        - message: Detailed message about the operation result
    """
    # Transaction management is handled by the session context manager

    try:
        # Verify test set exists AND belongs to organization (SECURITY CRITICAL)
        _, error_response = _validate_test_set(db, test_set_id, organization_id, user_id)
        if error_response:
            return {**error_response, "removed_associations": 0}

        # Check if any of the provided test IDs are actually associated with the test set
        existing_associations = db.execute(
            test_test_set_association.select().where(
                test_test_set_association.c.test_set_id == test_set_id,
                test_test_set_association.c.test_id.in_(test_ids),
                test_test_set_association.c.organization_id == organization_id,
            )
        ).fetchall()

        if not existing_associations:
            return {
                "success": False,
                "total_tests": len(test_ids),
                "removed_associations": 0,
                "message": "None of the provided test IDs are associated with this test set",
            }

        removed_count = len(
            test_set_crud.remove_tests_from_test_set(db, test_set_id, test_ids, organization_id)
        )

        # Build detailed message
        message = f"Successfully removed {removed_count} test associations"

        # Update test set attributes if any associations were removed
        if removed_count > 0:
            from rhesis.backend.app.services.test_set import update_test_set_attributes

            update_test_set_attributes(
                db=db,
                test_set_id=test_set_id,
                organization_id=organization_id,
                user_id=user_id,
            )

        # Transaction commit/rollback is handled by the session context manager

        return {
            "success": True,
            "total_tests": len(test_ids),
            "removed_associations": removed_count,
            "message": message,
        }

    except Exception:
        logger.exception("Removing tests from test set %s failed", test_set_id)
        return {
            "success": False,
            "total_tests": len(test_ids),
            "removed_associations": 0,
            "message": "An error occurred while removing test associations.",
        }


def _get_user_llm(db: Session, user: User):
    """The user's generation model; a build failure becomes ``ModelNotConfiguredError``
    so the route can tell it apart from a bad request."""
    return build_model_or_raise(db, user, "generation")


def extract_test_from_conversation(
    db: Session,
    messages: List[schemas.ConversationMessage],
    user: User,
    test_type: str = "Multi-Turn",
) -> schemas.ConversationTestExtractionResponse:
    """
    Extract test metadata from a conversation without creating a test.

    Returns pre-filled fields that a user can review/edit before saving.

    Args:
        db: Database session
        messages: List of conversation messages (role + content)
        user: Current authenticated user
        test_type: "Single-Turn" or "Multi-Turn"

    Returns:
        ConversationTestExtractionResponse with pre-filled test fields
    """
    if not messages or len(messages) < 1:
        raise ValueError("At least one message is required")

    if test_type == "Single-Turn":
        return _extract_single_turn_test(db, messages, user)
    else:
        return _extract_multi_turn_test(db, messages, user)


# Enough names for a project's requirements without making the prompt unbounded.
MAX_REQUIREMENT_CHOICES = 200


def _existing_requirement(
    db: Session, model: Any, messages: List[schemas.ConversationMessage], user: User
) -> str:
    """The requirement the conversation tests, or "" when none fits. The model only picks from
    existing names, so the draft never suggests a new one."""
    from rhesis.sdk.synthesizers.utils import canonical_requirement

    names = [
        name
        for (name,) in db.query(models.Requirement.name)
        .filter(
            models.Requirement.organization_id == user.organization_id,
            models.Requirement.deleted_at.is_(None),
        )
        .order_by(models.Requirement.name)
        .limit(MAX_REQUIREMENT_CHOICES)
    ]
    if not names:
        return ""
    choices = "\n".join(f"- {name}" for name in names)
    try:
        picked = model.generate(
            prompt=(
                "Which of these requirements does the conversation below test? Answer with one "
                "name exactly as listed, or null if none of them fits.\n\n"
                f"Requirements:\n{choices}\n\nConversation:\n{_conversation_text(messages)}\n"
            ),
            schema=schemas.RequirementPick,
            temperature=0.1,
        )
    except Exception:
        # Only a suggestion: the draft is still useful without one.
        logger.warning("Could not suggest a requirement", exc_info=True)
        return ""
    return canonical_requirement(picked.get("requirement"), names) or ""


def _conversation_text(messages: List[schemas.ConversationMessage]) -> str:
    return "\n".join(f"{msg.role.upper()}: {msg.content}" for msg in messages)


def _extract_single_turn_test(
    db: Session,
    messages: List[schemas.ConversationMessage],
    user: User,
) -> schemas.ConversationTestExtractionResponse:
    """Extract single-turn test metadata from a user message."""
    user_msg = next((m for m in messages if m.role == "user"), None)
    assistant_msg = next((m for m in messages if m.role == "assistant"), None)

    if not user_msg:
        raise ValueError("A user message is required for single-turn tests")

    model = _get_user_llm(db, user)

    extraction_prompt = (
        "Analyze the following user message sent to an AI assistant"
        " and classify it.\n\n"
        f"User message: {user_msg.content}\n"
    )
    if assistant_msg:
        extraction_prompt += f"\nAssistant response: {assistant_msg.content}\n"

    extraction_prompt += (
        "\nExtract:\n"
        "- category: Whether the scenario is Harmless or Harmful\n"
        "- topic: The domain or subject area\n"
    )

    extraction = model.generate(
        prompt=extraction_prompt,
        schema=schemas.SingleTurnTestExtraction,
        temperature=0.1,
    )

    return schemas.ConversationTestExtractionResponse(
        test_type="Single-Turn",
        requirement=_existing_requirement(db, model, messages, user),
        category=extraction["category"],
        topic=extraction["topic"],
        prompt_content=user_msg.content,
        expected_response=(assistant_msg.content if assistant_msg else None),
    )


def _extract_multi_turn_test(
    db: Session,
    messages: List[schemas.ConversationMessage],
    user: User,
) -> schemas.ConversationTestExtractionResponse:
    """Extract multi-turn test metadata using the MultiTurnSynthesizer."""
    from rhesis.sdk.synthesizers.multi_turn.base import (
        GenerationConfig,
        MultiTurnSynthesizer,
    )

    if len(messages) < 2:
        raise ValueError(
            "At least two messages (one user and one assistant) are required for multi-turn tests"
        )

    model = _get_user_llm(db, user)

    config = GenerationConfig(
        generation_prompt=(
            "Based on the following real conversation between a user and "
            "an AI assistant (provided in the additional context), create "
            "a multi-turn test case that captures the interaction pattern, "
            "intent, and requirement being demonstrated. The test should "
            "reproduce the scenario observed in the conversation."
        ),
        additional_context=_conversation_text(messages),
    )

    synthesizer = MultiTurnSynthesizer(
        config=config,
        model=model,
        batch_size=1,
    )

    generated_tests = synthesizer._generate_batch()

    if not generated_tests:
        raise ValueError("Synthesizer failed to generate a test from the conversation")

    test_dict = generated_tests[0]

    return schemas.ConversationTestExtractionResponse(
        test_type="Multi-Turn",
        requirement=_existing_requirement(db, model, messages, user),
        category=test_dict["category"],
        topic=test_dict["topic"],
        test_configuration=test_dict.get("test_configuration"),
    )
