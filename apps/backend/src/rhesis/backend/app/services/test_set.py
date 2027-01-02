import json
import logging
import random
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, contains_eager

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import (
    ERROR_BULK_CREATE_FAILED,
    ERROR_INVALID_UUID,
    ERROR_TEST_SET_NOT_FOUND,
    REQUIREMENT_LIST_KEY,
    EntityType,
    TestSetType,
)
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.models import Prompt, TestSet
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.outcomes import run_pass_rate
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.quota.enforcement import enforce_quota
from rhesis.backend.app.services.set_judges import attach_judges, resolve_judges
from rhesis.backend.app.services.test import bulk_create_test_set_associations, bulk_create_tests

if TYPE_CHECKING:
    from rhesis.backend.app.schemas.test_set import TagMatch

from rhesis.backend.app.utils.crud_utils import get_or_create_status, get_or_create_type_lookup
from rhesis.backend.app.utils.query_utils import QueryBuilder, include
from rhesis.backend.app.utils.uuid_utils import (
    ensure_owner_id,
    sanitize_uuid_field,
    validate_uuid_list,
    validate_uuid_parameters,
)

logger = logging.getLogger(__name__)


def get_test_set(db: Session, test_set_id: uuid.UUID, organization_id: str | None = None):
    """Get test set by ID with organization filtering for security.

    Raises ItemDeletedException for a soft-deleted test set.
    """
    from rhesis.backend.app.utils.crud_utils import _check_and_raise_if_deleted

    item = (
        QueryBuilder(db, TestSet)
        .with_deleted()
        .with_custom_filter(lambda q: q.filter(TestSet.id == test_set_id))
        .with_related(
            # TestSet.prompts is one-to-many -- include() picks selectinload for
            # it automatically, avoiding the cartesian-product blowup a plain
            # joinedload(TestSet.prompts) would cause once fanned out across
            # nested joinedload(Prompt.*) chains.
            include(TestSet.prompts, Prompt.category),
            include(TestSet.prompts, Prompt.attack_category),
            include(TestSet.prompts, Prompt.topic),
            include(TestSet.prompts, Prompt.requirement),
            # Temporarily disabled due to entity_type column issue
            # include(TestSet.prompts, Prompt.source),
            include(TestSet.prompts, Prompt.status),
            include(TestSet.prompts, Prompt.user),
        )
        .with_organization_filter(organization_id)
        .first()
    )
    return _check_and_raise_if_deleted(item, TestSet, test_set_id, False)


def keep_generated_descriptions(test_set: models.TestSet, generated: Any) -> None:
    """Give *test_set* the descriptions written during generation, unless it already has its own.

    *generated* is the SDK test set the synthesizer returned.
    """
    if not test_set.description and generated.description:
        test_set.description = generated.description
    if not test_set.short_description and generated.short_description:
        test_set.short_description = generated.short_description


def create_pending_test_set(
    db: Session,
    name: str,
    organization_id: str,
    user_id: str,
    project_id: str,
    task_id: str,
    requested_tests: int,
    test_type: TestSetType = None,
    description: Optional[str] = None,
) -> models.TestSet:
    """Create an empty TestSet row immediately, before background generation begins.

    The row is stamped with generation.status='in_progress' in its attributes so
    the frontend can show a loading state on the detail page while the worker
    fills in the tests.

    The project_id is set explicitly on the model (not via auto_stamp) so the
    test set always lands in the correct project regardless of the session scope.

    Args:
        db: Database session (caller manages the transaction)
        name: Test set name (required)
        organization_id: Organization UUID string
        user_id: User UUID string
        project_id: Project UUID string (required; the test set must belong to a project)
        task_id: Celery task ID for tracking
        requested_tests: How many tests were requested
        test_type: Optional TestSetType; defaults to SINGLE_TURN
        description: Optional description; when absent the job keeps the generated one

    Returns:
        Created TestSet model instance (not yet committed)
    """
    defaults = load_defaults()

    resolved_type = (
        test_type if test_type else TestSetType.from_string(defaults["test_set"]["test_set_type"])
    )
    test_set_type_value = TestSetType.get_value(resolved_type)

    test_set_status = get_or_create_status(
        db=db,
        name=defaults["test_set"]["status"],
        entity_type=EntityType.GENERAL,
        organization_id=organization_id,
        user_id=user_id,
    )

    license_type = get_or_create_type_lookup(
        db=db,
        type_name="LicenseType",
        type_value=defaults["test_set"]["license_type"],
        organization_id=organization_id,
        user_id=user_id,
    )

    test_set_type_lookup = get_or_create_type_lookup(
        db=db,
        type_name="TestSetType",
        type_value=test_set_type_value,
        organization_id=organization_id,
        user_id=user_id,
    )

    test_set = test_set_crud.create_test_set(
        db,
        dict(
            name=name,
            description=description,
            status_id=test_set_status.id,
            license_type_id=license_type.id,
            test_set_type_id=test_set_type_lookup.id,
            user_id=user_id,
            organization_id=organization_id,
            project_id=project_id,
            owner_id=ensure_owner_id(None, user_id),
            priority=defaults["test_set"]["priority"],
            visibility=defaults["test_set"]["visibility"],
            attributes={
                "metadata": {
                    "total_tests": 0,
                    "categories": [],
                    REQUIREMENT_LIST_KEY: [],
                    "topics": [],
                    "license_type": defaults["test_set"]["license_type"],
                    "generation": {
                        "status": "in_progress",
                        "task_id": task_id,
                        "requested_tests": requested_tests,
                    },
                }
            },
        ),
        organization_id=organization_id,
        user_id=user_id,
    )

    return test_set


def load_defaults():
    """Load default values from bulk_defaults.json"""
    defaults_path = Path(__file__).parent / "bulk_defaults.json"
    with open(defaults_path) as f:
        return json.load(f)


def generate_test_set_attributes(
    db: Session,
    test_set: models.TestSet,
    defaults: Dict[str, Any],
    license_type: models.TypeLookup,
) -> Dict[str, Any]:
    """
    Generate or update test set attributes based on its associated tests and prompts.

    Args:
        db: Database session
        test_set: The test set to generate attributes for
        defaults: Default values from bulk_defaults.json
        license_type: The license type for the test set

    Returns:
        Dict containing the complete attributes structure
    """
    # Eager-load per-test relationships in one query instead of lazily fetching
    # topic/requirement/category/prompt for each test in test_set.tests (N+1).
    # Filtered by test_sets.any(...) rather than test_set.tests -- the caller's
    # test_set isn't guaranteed to have that many-to-many relationship loaded.
    tests = (
        QueryBuilder(db, models.Test)
        .with_custom_filter(lambda q: q.filter(models.Test.test_sets.any(id=test_set.id)))
        .with_related(
            include(models.Test.topic),
            include(models.Test.requirement),
            include(models.Test.category),
            include(models.Test.prompt),
        )
        .all()
    )

    # Get all unique IDs and names for each dimension (skip tests with None values)
    topics = list(set(str(test.topic_id) for test in tests if test.topic_id))
    requirements = list(set(str(test.requirement_id) for test in tests if test.requirement_id))
    categories = list(set(str(test.category_id) for test in tests if test.category_id))

    # Get all unique names for metadata (skip tests with None relationships)
    topic_names = list(set(test.topic.name for test in tests if test.topic))
    requirement_names = list(set(test.requirement.name for test in tests if test.requirement))
    category_names = list(set(test.category.name for test in tests if test.category))

    # Get a random prompt's content for the sample (now through tests)
    sample = None
    if tests:
        # Filter tests that have prompts with content
        tests_with_prompts = [test for test in tests if test.prompt and test.prompt.content]
        if tests_with_prompts:
            sample = random.choice(tests_with_prompts).prompt.content

    # Count unique prompts (in case multiple tests reference the same prompt)
    unique_prompt_ids = set(str(test.prompt_id) for test in tests if test.prompt_id)
    total_prompts = len(unique_prompt_ids)

    # Extract unique documents from test metadata
    documents_dict = {}
    for test in tests:
        if test.test_metadata and "sources" in test.test_metadata:
            for source in test.test_metadata["sources"]:
                if "source" in source and source["source"] not in documents_dict:
                    documents_dict[source["source"]] = {
                        "document": source["source"],
                        "name": source.get("name", source["source"]),
                        "description": source.get("description", ""),
                    }

    metadata = {
        "sample": sample,
        "topics": topic_names,
        REQUIREMENT_LIST_KEY: requirement_names,
        "categories": category_names,
        "license_type": license_type.type_value,
        "total_prompts": total_prompts,
        "total_tests": len(tests),
    }

    if documents_dict:
        metadata["sources"] = list(documents_dict.values())

    # Merged onto what the test set already holds: this function owns the four keys
    # below and nothing else. A garak-imported set keeps the attributes that say
    # which probe built it, without which it can never be synced again.
    return {
        **(test_set.attributes or {}),
        "topics": topics,
        REQUIREMENT_LIST_KEY: requirements,
        "categories": categories,
        "metadata": metadata,
    }


def set_type_id(db: Session, type_value: str, organization_id: str, user_id: str) -> UUID:
    return get_or_create_type_lookup(
        db=db,
        type_name="TestSetType",
        type_value=type_value,
        organization_id=organization_id,
        user_id=user_id,
    ).id


def create_test_set_row(
    db: Session,
    data: schemas.TestSetBulkCreate,
    type_value: str,
    organization_id: str,
    user_id: str,
    **columns: Any,
) -> models.TestSet:
    """The test set a bulk request describes, still without its tests and metrics.
    ``columns`` are set beside what the request names."""
    defaults = load_defaults()["test_set"]
    status = get_or_create_status(
        db=db,
        name=defaults["status"],
        entity_type=EntityType.GENERAL,
        organization_id=organization_id,
        user_id=user_id,
    )
    license_type = get_or_create_type_lookup(
        db=db,
        type_name="LicenseType",
        type_value=defaults["license_type"],
        organization_id=organization_id,
        user_id=user_id,
    )
    return test_set_crud.create_test_set(
        db,
        dict(
            name=data.name,
            description=data.description,
            short_description=data.short_description,
            status_id=status.id,
            license_type_id=license_type.id,
            test_set_type_id=set_type_id(db, type_value, organization_id, user_id),
            user_id=user_id,
            organization_id=organization_id,
            owner_id=ensure_owner_id(data.owner_id, user_id),
            assignee_id=sanitize_uuid_field(data.assignee_id),
            priority=data.priority or defaults["priority"],
            visibility=defaults["visibility"],
            attributes={},  # Will be updated after tests are created
            **columns,
        ),
        organization_id=organization_id,
        user_id=user_id,
    )


def bulk_create_test_set(
    db: Session,
    test_set_data: Dict[str, Any] | schemas.TestSetBulkCreate,
    organization_id: str,
    user_id: str,
    test_set_type: TestSetType = None,
    skip_prompt_dedup: bool = False,
) -> models.TestSet:
    """Create a test set with its associated tests in a single operation.

    Args:
        db: Database session
        test_set_data: Test set data (dict or schema)
        organization_id: Organization ID
        user_id: User ID
        test_set_type: Test set type (TestSetType.SINGLE_TURN or TestSetType.MULTI_TURN).
                      If not provided, defaults to TestSetType.SINGLE_TURN.
        skip_prompt_dedup: Passed through to ``bulk_create_tests`` — skip the
            duplicate-content SELECT when prompt content is always unique
            (e.g. bulk Garak imports).

    Returns:
        Created TestSet model instance
    """
    defaults = load_defaults()

    # Validate input UUIDs
    validation_error = validate_uuid_parameters(organization_id, user_id)
    if validation_error:
        logger.error(f"bulk_create_test_set - UUID validation failed: {validation_error}")
        raise Exception(ERROR_BULK_CREATE_FAILED.format(entity="test set", error=validation_error))

    try:
        # Convert dictionary to schema if needed
        if isinstance(test_set_data, dict):
            test_set_data = schemas.TestSetBulkCreate(**test_set_data)

        # Use provided test_set_type or fall back to default
        if test_set_type:
            test_set_type_value = TestSetType.get_value(test_set_type)
        else:
            test_set_type_value = defaults["test_set"]["test_set_type"]

        test_set = create_test_set_row(
            db, test_set_data, test_set_type_value, organization_id, user_id
        )

        # Create tests and associate with test set, using the same type as the test set
        bulk_create_tests(
            db=db,
            tests_data=test_set_data.tests,
            organization_id=organization_id,
            user_id=user_id,
            test_set_id=str(test_set.id),
            test_type_value=test_set_type_value,
            skip_prompt_dedup=skip_prompt_dedup,
        )

        if test_set_data.metrics:
            judges = resolve_judges(db, test_set_data.metrics, organization_id, user_id)
            attach_judges(db, test_set.id, judges, organization_id, user_id)

        # Refresh test set to get all relationships
        db.refresh(test_set)

        # Generate and update attributes
        test_set.attributes = generate_test_set_attributes(
            db=db, test_set=test_set, defaults=defaults, license_type=test_set.license_type
        )

        # Transaction commit/rollback is handled by the session context manager
        return test_set

    except ValidationError as e:
        # The uploaded test set is malformed -- the caller's fault, so it must not
        # be laundered into a bare Exception. Reported as which fields failed and
        # why: pydantic's own str() echoes the submitted values back.
        problems = "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in e.errors()
        )
        raise ValueError(f"Invalid test set data: {problems}") from e
    except (IntegrityError, ValueError):
        # A constraint the caller tripped (duplicate name, bad reference) or a judge that
        # doesn't exist. Left intact so handle_database_exceptions maps it to a 4xx.
        raise
    except Exception as e:
        raise Exception(f"Failed to create test set: {str(e)}") from e


def create_test_set_associations(
    db: Session, test_set_id: str, test_ids: List[str], organization_id: str, user_id: str
) -> Dict[str, Any]:
    """Associate multiple tests with a test set."""
    logger.info("Starting create_test_set_associations")
    logger.info(f"Input test_set_id: {test_set_id}")
    logger.info(f"Input test_ids: {test_ids}")

    # Validate input UUIDs
    validation_error = validate_uuid_parameters(test_set_id, organization_id, user_id)
    if validation_error:
        error_response = {
            "success": False,
            "total_tests": len(test_ids),
            "message": ERROR_INVALID_UUID.format(error=validation_error),
        }
        logger.info(f"UUID validation failed, returning: {error_response}")
        return error_response

    # Validate test IDs list
    test_ids_validation_error = validate_uuid_list(test_ids)
    if test_ids_validation_error:
        error_response = {
            "success": False,
            "total_tests": len(test_ids),
            "message": ERROR_INVALID_UUID.format(error=test_ids_validation_error),
        }
        logger.info(f"Test IDs validation failed, returning: {error_response}")
        return error_response

    try:
        # Validate test set exists AND belongs to the organization (SECURITY CRITICAL)
        test_set = (
            db.query(models.TestSet)
            .filter(
                models.TestSet.id == test_set_id,
                models.TestSet.organization_id == UUID(organization_id),
            )
            .first()
        )
        if not test_set:
            error_response = {
                "success": False,
                "total_tests": 0,
                "message": ERROR_TEST_SET_NOT_FOUND.format(test_set_id=test_set_id),
            }
            logger.info(f"Test set not found, returning: {error_response}")
            return error_response

        logger.info("Test set found, calling bulk_create_test_set_associations")
        # Create associations and get result
        bulk_result = bulk_create_test_set_associations(
            db=db,
            test_ids=test_ids,
            test_set_id=test_set_id,
            organization_id=organization_id,
            user_id=user_id,
        )
        logger.info(f"Result from bulk_create_test_set_associations: {bulk_result}")

        # If any associations were created, update test set attributes
        if bulk_result["new_associations"] > 0:
            logger.info("New associations created, updating test set attributes")
            db.refresh(test_set)
            test_set.attributes = generate_test_set_attributes(
                db=db,
                test_set=test_set,
                defaults=load_defaults(),
                license_type=test_set.license_type,
            )
            # Transaction commit is handled by the session context manager

        logger.info(f"Returning final result: {bulk_result}")
        return bulk_result

    except Exception:
        logger.exception("Associating tests with test set %s failed", test_set_id)
        return {
            "success": False,
            "total_tests": len(test_ids),
            "message": "An error occurred while creating test set associations.",
        }


def remove_test_set_associations(
    db: Session, test_set_id: str, test_ids: List[str], organization_id: str, user_id: str
) -> Dict[str, Any]:
    """Remove associations between tests and a test set."""
    # Validate input UUIDs
    validation_error = validate_uuid_parameters(test_set_id, organization_id, user_id)
    if validation_error:
        return {
            "success": False,
            "total_tests": len(test_ids),
            "removed_associations": 0,
            "message": ERROR_INVALID_UUID.format(error=validation_error),
        }

    # Validate test IDs list
    test_ids_validation_error = validate_uuid_list(test_ids)
    if test_ids_validation_error:
        return {
            "success": False,
            "total_tests": len(test_ids),
            "removed_associations": 0,
            "message": ERROR_INVALID_UUID.format(error=test_ids_validation_error),
        }

    try:
        # Get test set and verify it exists AND belongs to the organization (SECURITY CRITICAL)
        test_set = (
            db.query(models.TestSet)
            .filter(
                models.TestSet.id == test_set_id,
                models.TestSet.organization_id == UUID(organization_id),
            )
            .first()
        )
        if not test_set:
            return {
                "success": False,
                "total_tests": 0,
                "removed_associations": 0,
                "message": ERROR_TEST_SET_NOT_FOUND.format(test_set_id=test_set_id),
            }

        removed_count = len(
            test_set_crud.remove_tests_from_test_set(db, test_set_id, test_ids, organization_id)
        )

        # Refresh test set to get updated relationships
        db.refresh(test_set)

        # Update attributes
        test_set.attributes = generate_test_set_attributes(
            db=db,
            test_set=test_set,
            defaults=load_defaults(),
            license_type=test_set.license_type,
        )

        # Transaction commit is handled by the session context manager

        return {
            "success": True,
            "total_tests": len(test_ids),
            "removed_associations": removed_count,
            "message": f"Successfully removed {removed_count} test associations",
        }

    except Exception:
        logger.exception("Removing tests from test set %s failed", test_set_id)
        return {
            "success": False,
            "total_tests": len(test_ids),
            "removed_associations": 0,
            "message": "Failed to remove test set associations.",
        }


def update_test_set_attributes(
    db: Session,
    test_set_id: str,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> None:
    """
    Regenerate and update the attributes for a test set based on its current associated tests.

    Args:
        db: Database session
        test_set_id: UUID string of the test set to update
        organization_id: Organization ID for tenant context
        user_id: User ID for tenant context
    """
    from uuid import UUID

    from rhesis.backend.app.crud.test_set import get_test_set
    from rhesis.backend.app.utils.database_exceptions import ItemDeletedException

    # Validate UUID
    try:
        test_set_uuid = UUID(test_set_id)
    except ValueError:
        raise ValueError(ERROR_INVALID_UUID.format(entity="test set", id=test_set_id))

    try:
        test_set = get_test_set(db, test_set_uuid, organization_id, user_id)
    except ItemDeletedException:
        test_set = None

    if not test_set:
        # Test set may not exist or may have been soft-deleted; nothing to update.
        return

    # Explorer and metric tuning test sets manage their own attributes; skip regeneration.
    if test_set.explorer_row or test_set.metric_id:
        return

    # Get defaults and license type - use test_set's organization context
    defaults = load_defaults()
    license_type = get_or_create_type_lookup(
        db=db,
        type_name="LicenseType",
        type_value=defaults["test_set"]["license_type"],
        organization_id=str(test_set.organization_id),
        user_id=str(test_set.user_id),
    )

    # Regenerate attributes
    test_set.attributes = generate_test_set_attributes(
        db=db, test_set=test_set, defaults=defaults, license_type=license_type
    )
    db.flush()

    # Transaction commit is handled by the session context manager


def get_last_completed_test_run(
    db: Session,
    test_set_identifier: str,
    endpoint_id: uuid.UUID,
    organization_id: str,
    user_id: str,
) -> Any:
    """Return a summary of the most recent completed test run for a
    test set + endpoint combination.

    Returns:
        Dict with id, status, created_at, test_count, pass_rate;
        or None if no completed run exists.

    Raises:
        ItemDeletedException: If test_set_identifier resolves to a
            soft-deleted test set (via test_set_crud.resolve_test_set).
    """
    from rhesis.backend.app.models.status import Status
    from rhesis.backend.app.models.test_configuration import (
        TestConfiguration,
    )
    from rhesis.backend.app.models.test_run import TestRun
    from rhesis.backend.jobs.enums import RunStatus

    # Resolve test set
    db_test_set = test_set_crud.resolve_test_set(
        test_set_identifier, db, organization_id=organization_id
    )
    if db_test_set is None:
        return None

    # Find the most recent completed test run for this test set + endpoint
    test_run = (
        db.query(TestRun)
        .join(
            TestConfiguration,
            TestRun.test_configuration_id == TestConfiguration.id,
        )
        .join(Status, TestRun.status_id == Status.id)
        .options(contains_eager(TestRun.status))
        .filter(
            TestConfiguration.test_set_id == db_test_set.id,
            TestConfiguration.endpoint_id == uuid.UUID(str(endpoint_id)),
            TestRun.organization_id == uuid.UUID(organization_id),
            Status.name == RunStatus.COMPLETED.value,
        )
        .order_by(TestRun.created_at.desc())
        .first()
    )

    if test_run is None:
        return None

    from rhesis.backend.jobs.execution.result_processor import get_test_statistics_for_runs

    stats = get_test_statistics_for_runs(db, [test_run.id], organization_id=organization_id)[
        str(test_run.id)
    ]
    total_count = stats["total"]
    rate = run_pass_rate(stats["passed"], stats["failed"], stats["errors"])
    pass_rate = round(rate * 100, 1) if rate is not None else 0.0

    status_name = None
    if test_run.status:
        status_name = test_run.status.name

    return {
        "id": str(test_run.id),
        "nano_id": test_run.nano_id,
        "name": test_run.name,
        "status": status_name,
        "created_at": (test_run.created_at.isoformat() if test_run.created_at else None),
        "test_count": total_count,
        "pass_rate": pass_rate,
    }


class NothingToRun(UserFacingValueError):
    """A test set that exists and is readable, but holds no test this run would execute.

    A ``ValueError`` so a single run still refuses exactly as before. A batch catches it
    on its own, to leave that set out instead of refusing every set along with it.
    """


def resolve_execution_targets(
    db: Session,
    test_set_identifier: str,
    endpoint_id: uuid.UUID,
    current_user: models.User,
    tests_tagged: Sequence[str] = (),
    tests_tagged_match: "TagMatch | None" = None,
    versions: Dict[str, Any] | None = None,
) -> tuple[models.TestSet, models.Endpoint]:
    """The test set and endpoint a run would use, checked the way a run checks them.

    Raises ``ValueError`` when either is missing or the set has no tests (none carrying
    ``tests_tagged``, when given), and ``PermissionError`` when either belongs to another
    organization.
    """
    from rhesis.backend.app.crud import endpoint as endpoint_crud

    if not test_set_identifier:
        raise ValueError("test_set_identifier is required")
    if not endpoint_id:
        raise ValueError("endpoint_id is required")

    db_test_set = test_set_crud.resolve_test_set(
        test_set_identifier, db, organization_id=str(current_user.organization_id)
    )
    if db_test_set is None:
        raise UserFacingValueError(f"Test Set not found with identifier: {test_set_identifier}")
    logger.info(f"Successfully resolved test set: {db_test_set.name} (ID: {db_test_set.id})")

    db_endpoint = endpoint_crud.get_endpoint(
        db,
        endpoint_id=endpoint_id,
        organization_id=str(current_user.organization_id),
        user_id=str(current_user.id),
    )
    if not db_endpoint:
        from rhesis.backend.app.database import no_project_scope_hint

        raise UserFacingValueError(f"Endpoint not found: {endpoint_id}{no_project_scope_hint(db)}")
    logger.info(f"Successfully verified endpoint: {db_endpoint.name} (ID: {db_endpoint.id})")

    _validate_user_access(current_user, db_test_set, db_endpoint)
    if versions is not None:
        _validate_versions(db, db_test_set, versions, current_user)
    _validate_test_set_not_empty(
        db,
        db_test_set,
        tests_tagged,
        tests_tagged_match,
        versions["tests"] if versions is not None else None,
    )
    return db_test_set, db_endpoint


def resolve_metrics_source(
    db: Session,
    test_set_id: uuid.UUID,
    metrics: List[Dict[str, Any]] | None,
    versions: Dict[str, Any] | None = None,
) -> str:
    """Where a run's metrics come from: the request, the test set, or the requirements."""
    from rhesis.backend.app.schemas.test_set import MetricsSource

    if metrics:
        return MetricsSource.EXECUTION_TIME.value
    if versions is not None:
        of_test_set, in_file = versions["metrics"], versions
    else:
        of_test_set = test_set_crud.get_linked_metric_ids(db, test_set_id)
        in_file = test_set_crud.get_file_source(db, test_set_id)
    if not of_test_set:
        return MetricsSource.REQUIREMENT.value
    if requirement_metric_ids(in_file):
        return MetricsSource.TEST_SET_AND_REQUIREMENT.value
    return MetricsSource.TEST_SET.value


def create_test_set_configuration(
    db: Session,
    test_set_identifier: str,
    endpoint_id: uuid.UUID,
    current_user: models.User,
    *,
    test_configuration_attributes: Dict[str, Any] | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    metrics: List[Dict[str, Any]] | None = None,
    reference_test_run_id: uuid.UUID | None = None,
    execution_model_id: uuid.UUID | None = None,
    evaluation_model_id: uuid.UUID | None = None,
    experiment_id: uuid.UUID | None = None,
    experiment_version: str | None = None,
    experiment_environment: str | None = None,
    tests_tagged: Sequence[str] = (),
    tests_tagged_match: "TagMatch | None" = None,
    versions: Dict[str, Any] | None = None,
    check_quota: bool = True,
) -> tuple[models.TestSet, models.Endpoint, str]:
    """Check a run's targets and options and create its configuration, without starting it.

    ``check_quota`` is off when the caller already checked the quota for a whole group.
    ``versions`` are the versions of a file's tests and metrics to run; left out, a run that
    reuses another's outputs takes that run's.
    Returns the test set, the endpoint and the configuration id. Commits nothing.
    """
    logger.info(
        f"Configuring test set execution for identifier: {test_set_identifier} "
        f"and endpoint: {endpoint_id}, user: {current_user.id}"
    )
    if versions is None and reference_test_run_id:
        from rhesis.backend.app.crud.test_run import get_run_configuration_attributes

        versions = run_versions(get_run_configuration_attributes(db, reference_test_run_id))
    test_ids = versions["tests"] if versions is not None else None
    db_test_set, db_endpoint = resolve_execution_targets(
        db,
        test_set_identifier,
        endpoint_id,
        current_user,
        tests_tagged,
        tests_tagged_match,
        versions,
    )
    if check_quota:
        enforce_test_run_quota(
            db,
            str(current_user.organization_id),
            str(current_user.id),
            db_test_set.id,
            tests_tagged,
            repeats=run_repeats(test_configuration_attributes),
            test_ids=test_ids,
            match=tests_tagged_match,
        )
    # Only the checked arguments set the slice and the versions, never execution_options.
    test_configuration_attributes = {
        k: v
        for k, v in (test_configuration_attributes or {}).items()
        if k not in (TESTS_TAGGED_KEY, VERSIONS_KEY)
    }
    if versions is not None:
        test_configuration_attributes[VERSIONS_KEY] = versions
    if tests_tagged:
        test_configuration_attributes[TESTS_TAGGED_KEY] = list(tests_tagged)
        if tests_tagged_match is not None:
            test_configuration_attributes[TESTS_TAGGED_MATCH_KEY] = str(tests_tagged_match.value)

    # Validate reference test run if provided (output reuse / re-scoring)
    if reference_test_run_id:
        _validate_reference_test_run(
            db,
            reference_test_run_id,
            db_test_set,
            current_user,
            tests_tagged,
            test_ids,
            match=tests_tagged_match,
        )
        logger.info(f"Output reuse enabled: reference_test_run_id={reference_test_run_id}")

    metrics_source = resolve_metrics_source(db, db_test_set.id, metrics, versions)

    parameters_ref: Dict[str, Any] | None = None
    has_version = bool(experiment_version and str(experiment_version).strip())
    if experiment_id is not None or has_version or experiment_environment is not None:
        parameters_ref = {}
        if experiment_id is not None:
            parameters_ref["experiment_id"] = str(experiment_id)
        if experiment_version:
            parameters_ref["version"] = experiment_version
        if experiment_environment is not None:
            parameters_ref["environment"] = experiment_environment

    test_config_id = _create_test_configuration(
        db,
        endpoint_id,
        db_test_set.id,
        current_user,
        test_configuration_attributes,
        organization_id,
        user_id,
        metrics,
        metrics_source,
        reference_test_run_id=reference_test_run_id,
        execution_model_id=execution_model_id,
        evaluation_model_id=evaluation_model_id,
        parameters_ref=parameters_ref,
    )
    return db_test_set, db_endpoint, test_config_id


def execute_test_set_on_endpoint(
    db: Session,
    test_set_identifier: str,
    endpoint_id: uuid.UUID,
    current_user: models.User,
    test_configuration_attributes: Dict[str, Any] | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    metrics: List[Dict[str, Any]] | None = None,
    reference_test_run_id: uuid.UUID | None = None,
    execution_model_id: uuid.UUID | None = None,
    evaluation_model_id: uuid.UUID | None = None,
    experiment_id: uuid.UUID | None = None,
    experiment_version: str | None = None,
    experiment_environment: str | None = None,
    tests_tagged: Sequence[str] = (),
    tests_tagged_match: "TagMatch | None" = None,
    versions: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """
    Execute a test set against an endpoint by creating a test configuration
    and submitting it for execution.

    Args:
        db: Database session
        test_set_identifier: Test set identifier (UUID, nano_id, or slug)
        endpoint_id: Endpoint UUID
        current_user: Current authenticated user
        test_configuration_attributes: Optional attributes for test configuration
        organization_id: Organization ID for tenant context
        user_id: User ID for tenant context
        metrics: Optional list of execution-time metrics to override test set/requirement metrics.
                 Each metric should have: id, name, and optionally scope.
        reference_test_run_id: Optional UUID of a previous test run whose outputs
                 should be reused instead of calling the endpoint (re-scoring).
        tests_tagged: Run only the tests carrying these tags.
        tests_tagged_match: Whether a test needs any of them or all of them.
        versions: The versions of a file's tests and metrics to run, whatever the set shows.

    Returns:
        Dict containing execution status and metadata

    Raises:
        ValueError: For validation errors
        PermissionError: For access control errors
        RuntimeError: For execution errors
    """
    # A SAVEPOINT, so a refused run takes its configuration back with it.
    savepoint = db.begin_nested()
    try:
        db_test_set, db_endpoint, test_config_id = create_test_set_configuration(
            db,
            test_set_identifier,
            endpoint_id,
            current_user,
            test_configuration_attributes=test_configuration_attributes,
            organization_id=organization_id,
            user_id=user_id,
            metrics=metrics,
            reference_test_run_id=reference_test_run_id,
            execution_model_id=execution_model_id,
            evaluation_model_id=evaluation_model_id,
            experiment_id=experiment_id,
            experiment_version=experiment_version,
            experiment_environment=experiment_environment,
            tests_tagged=tests_tagged,
            tests_tagged_match=tests_tagged_match,
            versions=versions,
        )

        # Submit for execution (creates test run with Queued status)
        task_result, test_run_id, test_run_name = _submit_test_configuration_for_execution(
            db, test_config_id, current_user
        )
    except Exception:
        # Still active means nothing was committed, so there is no run to keep it for.
        if savepoint.is_active:
            savepoint.rollback()
        raise

    # Return success response
    response_data = {
        "status": "submitted",
        "message": f"Test set execution started for {db_test_set.name}",
        "test_set_id": str(db_test_set.id),
        "test_set_name": db_test_set.name,
        "endpoint_id": str(endpoint_id),
        "endpoint_name": db_endpoint.name,
        "test_configuration_id": test_config_id,
        "test_run_id": test_run_id,
        "test_run_name": test_run_name,
        "task_id": task_result.id,
    }
    logger.info(f"Successfully initiated test set execution: {response_data}")
    return response_data


#: How many times a run plays each test; in ``test_configuration.attributes``.
REPEATS_KEY = "repeats"


def run_repeats(attributes: Dict[str, Any] | None) -> int:
    """How many times a run plays each test, 1 unless the configuration asks for more."""
    from rhesis.backend.app.constants import MAX_RUN_REPEATS

    value = (attributes or {}).get(REPEATS_KEY)
    if isinstance(value, bool) or not isinstance(value, int):
        return 1
    return min(max(value, 1), MAX_RUN_REPEATS)


#: Where the tags a run filters its tests by live in ``test_configuration.attributes``.
TESTS_TAGGED_KEY = "tests_tagged"
TESTS_TAGGED_MATCH_KEY = "tests_tagged_match"


#: Where the versions a run was given live in ``test_configuration.attributes``:
#: ``{"tests": [id], "metrics": [id], "requirements": {id: [metric id]}, "holdout": share}``.
#: Absent, the run takes what the test set shows.
VERSIONS_KEY = "versions"
#: The share of a file's tests that are held out, in those versions and in ``file_source``.
HOLDOUT_KEY = "holdout"
#: The requirements a file defines, each with the metrics it gives them, in both places too.
REQUIREMENTS_KEY = "requirements"


def run_versions(attributes: Dict[str, Any] | None) -> Dict[str, Any] | None:
    """The versions of a file's tests and metrics a run was given, if it was given any."""
    versions = attributes.get(VERSIONS_KEY) if isinstance(attributes, dict) else None
    if not isinstance(versions, dict):
        return None
    found = {"tests": versions.get("tests") or [], "metrics": versions.get("metrics") or []}
    if versions.get(HOLDOUT_KEY):
        found[HOLDOUT_KEY] = versions[HOLDOUT_KEY]
    if versions.get(REQUIREMENTS_KEY):
        found[REQUIREMENTS_KEY] = versions[REQUIREMENTS_KEY]
    return found


def requirement_metric_ids(source: Dict[str, Any] | None) -> List[str]:
    """Every metric a run's versions, or a ``file_source``, give a requirement."""
    by_requirement = (source or {}).get(REQUIREMENTS_KEY) or {}
    return list(dict.fromkeys(i for ids in by_requirement.values() for i in ids))


def run_test_ids(attributes: Dict[str, Any] | None) -> List[str] | None:
    """The test versions a run was given; None for the tests its test set shows."""
    versions = run_versions(attributes)
    return versions["tests"] if versions is not None else None


def _validate_versions(
    db: Session, test_set: models.TestSet, versions: Dict[str, Any], user: models.User
) -> None:
    """Refuse versions that aren't this test set's, or metrics that don't exist."""
    wanted = set(versions["tests"])
    missing = len(wanted) - count_test_set_tests(db, test_set.id, test_ids=list(wanted))
    if missing:
        raise UserFacingValueError(
            f"{missing} of the {len(wanted)} test versions are not in {test_set.name!r}. "
            "Sync its file again, then run the versions the sync returns."
        )
    metrics = versions["metrics"] + requirement_metric_ids(versions)
    resolve_judges(db, metrics, str(user.organization_id), str(user.id))


def tagged_test_filter(attributes: Dict[str, Any] | None) -> List[str]:
    """The tags a run filters its tests by; empty means every test in the set."""
    tags = (attributes or {}).get(TESTS_TAGGED_KEY)
    return [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else []


def tagged_test_match(attributes: Dict[str, Any] | None) -> "TagMatch":
    """Whether a run's tags each had to be present, or any one of them was enough.

    Anything unrecognised reads as ``ANY``: that is what every run stored before the
    choice existed, and what a run means when it stored no mode at all.
    """
    from rhesis.backend.app.schemas.test_set import TagMatch

    stored = (attributes or {}).get(TESTS_TAGGED_MATCH_KEY)
    return TagMatch.ALL if stored == TagMatch.ALL.value else TagMatch.ANY


def run_tests_tagged(test_run: models.TestRun) -> List[str]:
    """The tags a finished run filtered its tests by, from its own snapshot first.

    A schedule reuses one configuration for all its runs, so the live configuration
    may have changed since this run started.
    """
    from rhesis.backend.app.services.run_config import RUN_CONFIG_KEY

    run_config = (test_run.attributes or {}).get(RUN_CONFIG_KEY)
    if isinstance(run_config, dict):
        return tagged_test_filter(run_config)
    config = test_run.test_configuration
    return tagged_test_filter(config.attributes if config else None)


def run_tests_tagged_match(test_run: models.TestRun) -> "TagMatch":
    """How a finished run matched its tags. Older snapshots lack it, so the live
    configuration answers for those."""
    from rhesis.backend.app.services.run_config import RUN_CONFIG_KEY

    run_config = (test_run.attributes or {}).get(RUN_CONFIG_KEY)
    if isinstance(run_config, dict) and TESTS_TAGGED_MATCH_KEY in run_config:
        return tagged_test_match(run_config)
    config = test_run.test_configuration
    return tagged_test_match(config.attributes if config else None)


def no_tagged_tests_message(test_set_name: str, tests_tagged: Sequence[str]) -> str:
    return f"No tests in {test_set_name} carry the tags: {', '.join(tests_tagged)}."


def count_test_set_tests(
    db: Session,
    test_set_id: uuid.UUID,
    tests_tagged: Sequence[str] = (),
    *,
    match: "TagMatch | None" = None,
    test_ids: Sequence[str] | None = None,
) -> int:
    """Count the tests a run of the set would execute, or only those carrying ``tests_tagged``.

    ``test_ids`` counts among those versions of a file's tests instead."""
    return test_set_crud.count_set_tests(
        db, test_set_id, tests_tagged, match=match, test_ids=test_ids, runnable=True
    )


def filter_tests_by_tags(
    db: Session,
    test_set_id: uuid.UUID,
    tests: List[models.Test],
    tests_tagged: Sequence[str],
    *,
    match: "TagMatch | None" = None,
    test_ids: Sequence[str] | None = None,
) -> List[models.Test]:
    """Keep the set's tests carrying ``tests_tagged``; all of them when there are none."""
    if not tests_tagged:
        return tests
    tagged = test_set_crud.tagged_set_test_ids(
        db, test_set_id, tests_tagged, match=match, test_ids=test_ids
    )
    return [t for t in tests if t.id in tagged]


#: Queued or running runs older than this stop holding quota back. A run stops
#: itself at EXECUTION_TIME_LIMIT, so an older one is almost always a crashed run
#: whose status never left "Progress".
IN_FLIGHT_RUN_WINDOW = timedelta(hours=24)


def _in_flight_run_tests(db: Session, organization_id: str, user_id: str) -> int:
    """Tests in the org's queued and running runs, which ``usage`` doesn't hold yet.

    Quota is per org, but project RLS fails closed: a session sees one
    project's runs (plus project-less ones) at a time, and no scope sees them
    all. So this sums project by project, each under its own scope.
    """
    from rhesis.backend.app.crud.test_run import sum_run_test_counts
    from rhesis.backend.app.database import sum_over_org_projects
    from rhesis.backend.jobs.enums import RunStatus

    statuses = [RunStatus.QUEUED.value, RunStatus.PROGRESS.value]
    since = datetime.now(timezone.utc) - IN_FLIGHT_RUN_WINDOW
    return sum_over_org_projects(
        db,
        organization_id,
        user_id,
        lambda project_id: sum_run_test_counts(db, organization_id, project_id, statuses, since),
    )


def enforce_test_run_quota(
    db: Session,
    organization_id: str,
    user_id: str,
    test_set_id: uuid.UUID,
    tests_tagged: Sequence[str] = (),
    repeats: int = 1,
    test_ids: Sequence[str] | None = None,
    match: "TagMatch | None" = None,
) -> None:
    """Refuse a run whose tests don't fit in the org's remaining test executions.

    The job records one test execution per test and repeat once the run ends, so
    this counts the same up front. Raises ``QuotaExceededError``.
    """
    tests = count_test_set_tests(db, test_set_id, tests_tagged, match=match, test_ids=test_ids)
    enforce_test_execution_quota(db, organization_id, user_id, tests * repeats)


def enforce_test_execution_quota(
    db: Session, organization_id: str, user_id: str, test_count: int
) -> None:
    """Refuse ``test_count`` more test executions unless they fit next to the runs in flight.

    Raises ``QuotaExceededError``.
    """
    org = db.get(Organization, organization_id)
    enforce_quota(
        db,
        str(organization_id),
        org,
        QuotaResource.TEST_EXECUTIONS,
        amount=test_count,
        reserved=_in_flight_run_tests(db, str(organization_id), str(user_id)),
    )


def _validate_test_set_not_empty(
    db: Session,
    test_set: models.TestSet,
    tests_tagged: Sequence[str] = (),
    match: "TagMatch | None" = None,
    test_ids: Sequence[str] | None = None,
) -> None:
    """Reject execution when a test set has no tests, or none carrying ``tests_tagged``."""
    if count_test_set_tests(db, test_set.id, tests_tagged, match=match, test_ids=test_ids) > 0:
        return
    if tests_tagged:
        raise NothingToRun(no_tagged_tests_message(test_set.name, tests_tagged))
    raise NothingToRun("Cannot execute test set with 0 tests. Please add tests before executing.")


def _validate_user_access(
    current_user: models.User, db_test_set: models.TestSet, db_endpoint: models.Endpoint
) -> None:
    """Validate user has access to both test set and endpoint."""
    # Check if user has access to the test set
    logger.debug(
        f"Checking user access to test set: user_org={current_user.organization_id}, "
        f"test_set_org={db_test_set.organization_id}"
    )
    if str(current_user.organization_id) != str(db_test_set.organization_id):
        logger.error(
            f"User {current_user.id} from org {current_user.organization_id} "
            f"cannot access test set {db_test_set.id} from org {db_test_set.organization_id}"
        )
        raise PermissionError("Access denied: test set belongs to different organization")

    # Check if user has access to the endpoint
    logger.debug(
        f"Checking user access to endpoint: user_org={current_user.organization_id}, "
        f"endpoint_org={db_endpoint.organization_id}"
    )
    if str(current_user.organization_id) != str(db_endpoint.organization_id):
        logger.error(
            f"User {current_user.id} from org {current_user.organization_id} "
            f"cannot access endpoint {db_endpoint.id} from org {db_endpoint.organization_id}"
        )
        raise PermissionError("Access denied: endpoint belongs to different organization")


def _validate_reference_test_run(
    db: Session,
    reference_test_run_id: uuid.UUID,
    db_test_set: models.TestSet,
    current_user: models.User,
    tests_tagged: Sequence[str] = (),
    test_ids: Sequence[str] | None = None,
    match: "TagMatch | None" = None,
) -> None:
    """Validate that the reference test run exists, belongs to the same
    organization, is associated with the same test set, and ran every test
    this run will reuse outputs for.

    Raises:
        ValueError: If validation fails
    """
    from rhesis.backend.app.crud.test_run import get_test_run

    db_ref_run = get_test_run(
        db,
        test_run_id=reference_test_run_id,
        organization_id=str(current_user.organization_id),
        user_id=str(current_user.id),
    )
    if not db_ref_run:
        raise ValueError(f"Reference test run not found: {reference_test_run_id}")

    # Verify the reference run is for the same test set
    if db_ref_run.test_configuration:
        ref_test_set_id = str(db_ref_run.test_configuration.test_set_id)
        if ref_test_set_id != str(db_test_set.id):
            raise ValueError("Reference test run belongs to a different test set")

    missing = test_set_crud.count_set_tests(
        db,
        db_test_set.id,
        tests_tagged,
        match=match,
        without_output_in_run=db_ref_run.id,
        test_ids=test_ids,
        runnable=True,
    )
    if missing:
        ref_tags = run_tests_tagged(db_ref_run)
        if ref_tags:
            raise ValueError(
                f"The reused run only ran the tests tagged {', '.join(ref_tags)}. "
                "Run those tags, or use fresh outputs."
            )
        raise ValueError(
            f"The reused run has no output for {missing} of this run's tests. Use fresh outputs."
        )


def _create_test_configuration(
    db: Session,
    endpoint_id: uuid.UUID,
    test_set_id: uuid.UUID,
    current_user: models.User,
    test_configuration_attributes: Dict[str, Any] | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    metrics: List[Dict[str, Any]] | None = None,
    metrics_source: str | None = None,
    reference_test_run_id: uuid.UUID | None = None,
    execution_model_id: uuid.UUID | None = None,
    evaluation_model_id: uuid.UUID | None = None,
    parameters_ref: Dict[str, Any] | None = None,
    commit: bool = True,
) -> str:
    """Create test configuration and return its ID as string.

    Args:
        db: Database session
        endpoint_id: Endpoint UUID
        test_set_id: Test set UUID
        current_user: Current authenticated user
        test_configuration_attributes: Optional attributes for test config
        organization_id: Organization ID for tenant context
        user_id: User ID for tenant context
        metrics: Optional list of execution-time metrics. When provided,
                 these override test set and requirement metrics.
        metrics_source: Source of metrics used for this execution.
                       One of: "requirement", "test_set", "execution_time"
        reference_test_run_id: Optional UUID of a previous test run whose
                 outputs should be reused (re-scoring).

    Returns:
        Test configuration ID as string
    """
    from rhesis.backend.app import schemas
    from rhesis.backend.app.crud import test_configuration as test_configuration_crud

    logger.debug(
        f"Creating test configuration for test_set_id={test_set_id}, "
        f"endpoint_id={endpoint_id}, user_id={current_user.id}"
    )

    # Prepare attributes with execution options
    attributes = {}
    if test_configuration_attributes:
        attributes.update(test_configuration_attributes)
        logger.debug(
            f"Adding execution options to test configuration: {test_configuration_attributes}"
        )

    # Add execution-time metrics if provided
    if metrics:
        attributes["metrics"] = metrics
        logger.debug(f"Adding {len(metrics)} execution-time metrics to test configuration")

    # Store the metrics source for later retrieval
    if metrics_source:
        attributes["metrics_source"] = metrics_source
        logger.debug(f"Metrics source set to: {metrics_source}")

    # Store reference_test_run_id for output reuse (re-scoring)
    if reference_test_run_id:
        attributes["reference_test_run_id"] = str(reference_test_run_id)
        attributes["is_rescore"] = True
        logger.debug(f"Output reuse enabled: reference_test_run_id={reference_test_run_id}")

    # Store per-run model overrides
    if execution_model_id:
        attributes["execution_model_id"] = str(execution_model_id)
        logger.debug(f"Execution model override: {execution_model_id}")
    if evaluation_model_id:
        attributes["evaluation_model_id"] = str(evaluation_model_id)
        logger.debug(f"Evaluation model override: {evaluation_model_id}")

    # Store experiment / label / version intent for queue-time resolution
    if parameters_ref:
        attributes["parameters_ref"] = parameters_ref
        logger.debug("Stored parameters_ref on test configuration for run snapshot")

    test_config = schemas.TestConfigurationCreate(
        endpoint_id=endpoint_id,
        test_set_id=test_set_id,
        user_id=current_user.id,
        organization_id=current_user.organization_id,
        attributes=attributes if attributes else None,
    )
    logger.debug(f"Test configuration schema created: {test_config}")

    # Create the test configuration
    db_test_config = test_configuration_crud.create_test_configuration(
        db=db,
        test_configuration=test_config,
        organization_id=organization_id,
        user_id=user_id,
        commit=commit,
    )
    # Access the ID immediately while we're still in the same transaction context
    # This avoids any potential session expiration or RLS context issues
    test_config_id = str(db_test_config.id)
    logger.info(f"Created test configuration with ID: {test_config_id}")

    # Return just the ID string instead of trying to access the object later
    return test_config_id


def _submit_test_configuration_for_execution(
    db: Session,
    test_config_id: str,
    current_user: models.User,
):
    """Create a Queued test run and submit the task for background execution.

    Returns:
        Tuple of (celery_result, test_run_id_str, test_run_name)
    """
    from rhesis.backend.app.crud import test_configuration as test_configuration_crud
    from rhesis.backend.app.services.test_configuration_execution import execute_configuration

    db_test_config = test_configuration_crud.get_test_configuration(
        db,
        test_configuration_id=uuid.UUID(test_config_id),
        organization_id=str(current_user.organization_id),
        user_id=str(current_user.id),
    )
    if not db_test_config:
        raise ValueError(f"Test configuration not found: {test_config_id}")

    # execute_test_set_on_endpoint has already checked the quota.
    result, test_run = execute_configuration(db, db_test_config, current_user, check_quota=False)
    logger.info(f"Test configuration execution submitted with task ID: {result.id}")
    return result, str(test_run.id), test_run.name
