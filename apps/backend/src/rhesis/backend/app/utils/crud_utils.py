"""
Utility functions for CRUD operations with improved readability and maintainability.
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Collection, Dict, List, Optional, Type, TypeVar, Union

from pydantic import BaseModel
from sqlalchemy import delete as sa_delete
from sqlalchemy import inspect
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, Session

from rhesis.backend.app.constants import EntityType

# Removed unused imports - legacy tenant functions no longer needed
from rhesis.backend.app.models import Category, Model, Requirement, Status, Topic, TypeLookup
from rhesis.backend.app.utils.database_exceptions import (
    ItemDeletedException,
    ItemNotFoundException,
    foreign_key_message,
    is_foreign_key_violation,
)
from rhesis.backend.app.utils.foreign_refs import (
    ForeignReferenceError,
    field_from_integrity_error,
    validate_foreign_references,
)
from rhesis.backend.app.utils.query_utils import QueryBuilder
from rhesis.backend.app.utils.uuid_utils import safe_uuid_convert

logger = logging.getLogger(__name__)

# Define a generic type variable
T = TypeVar("T")

# Common field names for entity identification
IDENTIFYING_FIELDS = ["name", "code", "external_id", "slug", "nano_id"]
UUID_FIELD_PATTERNS = ["UUID", "GUID", "uuid"]


def _convert_pydantic_to_dict(item_data: Union[Dict[str, Any], BaseModel]) -> Dict[str, Any]:
    """Convert Pydantic models to dictionary format."""
    if hasattr(item_data, "model_dump"):
        return item_data.model_dump()
    elif hasattr(item_data, "dict"):  # For older Pydantic versions
        return item_data.dict()
    return item_data


def _convert_pydantic_to_dict_exclude_unset(
    item_data: Union[Dict[str, Any], BaseModel],
) -> Dict[str, Any]:
    """Convert Pydantic models to dictionary format, excluding unset fields."""
    if hasattr(item_data, "model_dump"):
        return item_data.model_dump(exclude_unset=True)
    elif hasattr(item_data, "dict"):  # For older Pydantic versions
        return item_data.dict(exclude_unset=True)
    return item_data


def _is_uuid_field(model: Type[T], field_name: str) -> bool:
    """Check if a field is a UUID/GUID field."""
    if not hasattr(model, field_name):
        return False

    column = getattr(model, field_name)
    if not hasattr(column, "type"):
        return False

    field_type = str(column.type)
    return any(pattern in field_type for pattern in UUID_FIELD_PATTERNS) or field_name.endswith(
        "_id"
    )


def clean_strings_recursive(val: Any) -> Any:
    """Recursively clean strings to remove NUL chars and invalid UTF-8/surrogates."""
    if isinstance(val, str):
        val = val.replace("\x00", "")
        return val.encode("utf-8", "ignore").decode("utf-8")
    elif isinstance(val, dict):
        return {
            clean_strings_recursive(k) if isinstance(k, str) else k: clean_strings_recursive(v)
            for k, v in val.items()
        }
    elif isinstance(val, list):
        return [clean_strings_recursive(v) for v in val]
    return val


def _clean_string_fields(model: Type[T], item_data: Dict[str, Any]) -> Dict[str, Any]:
    """Clean string values to prevent DB errors (removing NUL chars and surrogates)."""
    cleaned_data = item_data.copy()

    columns = inspect(model).columns
    for field_name, field_value in list(cleaned_data.items()):
        if field_name in columns:
            cleaned_data[field_name] = clean_strings_recursive(field_value)

    return cleaned_data


def _clean_uuid_fields(model: Type[T], item_data: Dict[str, Any]) -> Dict[str, Any]:
    """Clean up empty string values for UUID fields to prevent database errors."""
    cleaned_data = item_data.copy()

    for field_name, field_value in list(cleaned_data.items()):
        if field_value == "" and _is_uuid_field(model, field_name):
            cleaned_data[field_name] = None

    return cleaned_data


def _auto_populate_tenant_fields(
    model: Type[T],
    item_data: Dict[str, Any],
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Dict[str, Any]:
    """Auto-populate organization_id and user_id from the provided tenant context."""
    columns = inspect(model).columns.keys()
    populated_data = item_data.copy()

    # The caller's org always wins: a body organization_id is never trusted.
    if (
        "organization_id" in columns
        and organization_id
        and (
            isinstance(organization_id, str)
            and organization_id.strip()
            or not isinstance(organization_id, str)
        )
    ):
        org_uuid = safe_uuid_convert(organization_id)
        if org_uuid:
            populated_data["organization_id"] = org_uuid

    # Auto-populate user_id (direct - no DB queries, no session variables!)
    if (
        "user_id" in columns
        and not populated_data.get("user_id")
        and user_id
        and (isinstance(user_id, str) and user_id.strip() or not isinstance(user_id, str))
    ):
        user_uuid = safe_uuid_convert(user_id)
        if user_uuid:
            populated_data["user_id"] = user_uuid

    return populated_data


def _prepare_item_data(
    model: Type[T],
    item_data: Union[Dict[str, Any], BaseModel],
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Dict[str, Any]:
    """Prepare item data for database operations (convert, clean UUIDs, populate tenant fields)."""
    # Convert Pydantic to dict
    data = _convert_pydantic_to_dict(item_data)

    # nano_id is server-owned: nothing in the backend ever writes one, so drop it here as
    # well as at the schema layer. This covers the dict-based callers that skip Pydantic.
    data.pop("nano_id", None)

    # id is server-owned too, with one exception: File pre-generates its primary key so the
    # storage path and the test_output JSONB marker can embed it before the row exists
    # (routers/file.py, tasks/execution/executors/results.py). Every other model's id is
    # dropped here, so a dict-based caller that skips Pydantic validation can't squat a UUID.
    if getattr(model, "__name__", None) != "File":
        data.pop("id", None)

    # Drop keys that have no corresponding ORM column on this model.
    # This handles schema fields (e.g. project_id on Base) that are absent from
    # models like Organization, User, and Project itself.
    model_columns = set(inspect(model).columns.keys())
    dropped_keys = [k for k in data if k not in model_columns]
    if dropped_keys:
        # Surfaced at debug level so an unexpected drop (e.g. a mistyped column or a
        # relationship-style input like "tags"/"tests") is discoverable without
        # changing behavior.
        logger.debug(
            "_prepare_item_data dropped non-column keys for %s: %s",
            getattr(model, "__name__", model),
            dropped_keys,
        )
    data = {k: v for k, v in data.items() if k in model_columns}

    # Clean string fields
    data = _clean_string_fields(model, data)

    # Clean UUID fields
    data = _clean_uuid_fields(model, data)

    # Auto-populate tenant fields using direct values
    data = _auto_populate_tenant_fields(model, data, organization_id, user_id)

    return data


def _prepare_update_data(
    db: Session, model: Type[T], item_data: Union[Dict[str, Any], BaseModel]
) -> Dict[str, Any]:
    """Prepare item data for update operations."""
    # Convert Pydantic to dict (excluding unset fields for updates)
    data = _convert_pydantic_to_dict_exclude_unset(item_data)

    # project_id is immutable — silently strip it from update payloads so callers
    # cannot accidentally (or maliciously) change the project scope of a record.
    data.pop("project_id", None)

    # Identity is immutable. Unlike creates (where FileCreate legitimately pre-generates
    # its primary key), no update path may ever rebind id or nano_id: update_item applies
    # every remaining key, so leaving these in would let a PUT repoint a row's identity.
    data.pop("id", None)
    data.pop("nano_id", None)

    # Token scopes are mint-time-only: the SP9 "scopes ⊆ issuer" + chained-mint
    # guard runs only at creation (routers/token.py). Stripping scopes here makes
    # them immutable across every update path (PUT, refresh, …) so a token's
    # capability set can never be widened after issue without re-minting.
    if model.__name__ == "Token":
        data.pop("scopes", None)

    # Clean string fields
    data = _clean_string_fields(model, data)

    # Clean UUID fields
    data = _clean_uuid_fields(model, data)

    return data


def _flush_with_fk_guard(db: Session, model: Type[T]) -> None:
    """Flush the pending write inside a savepoint, turning a foreign-key violation into a
    ForeignReferenceError (HTTP 400).

    Postgres checks FKs regardless of RLS, so a bad id would otherwise surface as a raw
    IntegrityError whose presence tells the caller whether that id exists elsewhere. The
    savepoint keeps the surrounding transaction usable after the rollback. The per-field
    message from DatabaseExceptionHandler is reused so a routed write keeps the same text
    it had when the error was caught at the router instead.
    """
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as error:
        if not is_foreign_key_violation(error):
            raise
        field = field_from_integrity_error(error, model)
        raise ForeignReferenceError(field or "reference", foreign_key_message(field)) from None


def _create_db_item_with_transaction(
    db: Session, model: Type[T], item_data: Dict[str, Any], commit: bool = True
) -> T:
    """Create database item. Transaction management is handled by the session context manager."""
    db_item = model(**item_data)

    db.add(db_item)
    _flush_with_fk_guard(db, model)  # Flush to get the ID and other generated values
    # One SELECT, so the caller gets a fully loaded row to serialise. Base sets
    # eager_defaults=False, so the insert returns the id but not created_at or
    # updated_at; without this they would each lazy-load on first access. Creating
    # many rows at once goes through stage_item instead, which skips all of this.
    db.refresh(db_item)

    # Note: commit parameter is kept for backward compatibility but transaction
    # management is now handled by get_db_with_tenant_variables() context manager

    return db_item


# ============================================================================
# Core CRUD Operations
# ============================================================================


def _check_and_raise_if_deleted(
    item: Optional[T],
    model: Type[T],
    item_id: uuid.UUID,
    include_deleted: bool = False,
) -> Optional[T]:
    """
    Helper function to check if an item is soft-deleted and raise exception if needed.

    Args:
        item: The item to check (or None if not found)
        model: SQLAlchemy model class (for exception message)
        item_id: ID of the item (for exception message)
        include_deleted: If True, don't raise exception for deleted items

    Returns:
        The item if it exists and is not deleted, or if include_deleted is True
        None if item doesn't exist

    Raises:
        ItemDeletedException: If item is soft-deleted and include_deleted is False
    """
    # If item doesn't exist at all, return None
    if item is None:
        return None

    # If item exists but is deleted, and we're not including deleted
    if not include_deleted and hasattr(item, "deleted_at") and item.deleted_at is not None:
        model_name = model.__name__ if hasattr(model, "__name__") else str(model)
        table_name = getattr(model, "__tablename__", model_name.lower())

        # Try to get the item's name or title for better UX
        item_name = None
        if hasattr(item, "name") and item.name:
            item_name = item.name
        elif hasattr(item, "title") and item.title:
            item_name = item.title

        raise ItemDeletedException(model_name, str(item_id), table_name, item_name)

    # Return the item (either active, or deleted but include_deleted=True)
    return item


def _check_and_raise_if_not_found(
    item: Optional[T],
    model: Type[T],
    item_id: uuid.UUID,
    raise_if_none: bool = True,
) -> Optional[T]:
    """
    Helper function to check if an item exists and raise 404 exception if not found.

    Args:
        item: The item to check (or None if not found)
        model: SQLAlchemy model class (for exception message)
        item_id: ID of the item (for exception message)
        raise_if_none: If True, raise exception when item is None (default: True)

    Returns:
        The item if it exists
        None if item doesn't exist and raise_if_none is False

    Raises:
        ItemNotFoundException: If item is None and raise_if_none is True
    """
    if item is None and raise_if_none:
        model_name = model.__name__ if hasattr(model, "__name__") else str(model)
        table_name = getattr(model, "__tablename__", model_name.lower())
        raise ItemNotFoundException(model_name, str(item_id), table_name)

    return item


def get_item(
    db: Session,
    model: Type[T],
    item_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
    include_deleted: bool = False,
) -> Optional[T]:
    """
    Get a single item by ID without eager-loading relationships.

    Args:
        db: Database session
        model: SQLAlchemy model class
        item_id: ID of the item to retrieve
        organization_id: Organization ID for filtering
        user_id: User ID for filtering
        include_deleted: If True, include soft-deleted records (default: False)

    Returns:
        Item or None if not found

    Raises:
        ItemDeletedException: If item is soft-deleted and include_deleted is False
    """
    # Always check with deleted items first to differentiate not-found vs deleted
    item = (
        QueryBuilder(db, model)
        .with_deleted()  # Always include deleted to check status
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .filter_by_id(item_id)
    )

    # Use helper to check deletion status and raise exception if needed
    return _check_and_raise_if_deleted(item, model, item_id, include_deleted)


def get_item_detail(
    db: Session,
    model: Type[T],
    item_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
    include_deleted: bool = False,
    project_id: str | None = None,
    related_fields: tuple | list | None = None,
    selectin_chains: list | None = None,
    extra_filter: Callable[[Query], Query] | None = None,
    derived_fields: bool = True,
    derived_cascade: Collection[str] | None = None,
) -> Optional[T]:
    """
    Get a single item with explicitly declared relationships eagerly loaded.

    Args:
        db: Database session
        model: SQLAlchemy model class
        item_id: ID of the item to retrieve
        organization_id: Organization ID for filtering
        user_id: User ID for filtering
        include_deleted: If True, include soft-deleted records (default: False)
        project_id: Project ID for filtering (defense-in-depth alongside
            the session auto-filter).  When provided the predicate is
            ``project_id = :pid OR project_id IS NULL`` so org-level rows
            remain visible.  ``None`` skips the filter.
        related_fields: Pre-built ``include(...)`` load options -- e.g. a
            module-level ``_ENTITY_RELATED_FIELDS`` tuple (see
            ``crud/behavior.py`` for the pattern). Passed straight to
            ``with_related``, so multi-hop chains and ``cols=`` scoping work
            exactly as they would calling ``include()`` directly. Only what
            the caller's response schema actually serializes should be
            listed here.
        selectin_chains: Extra relationship-name chains to load with nested
            selectinload, beyond ``related_fields`` -- e.g. a one-to-many
            relationship the response schema reads directly (custom
            polymorphic relationships bypass the comments/tasks/files/tags
            mixin defaults). Mirrors get_items_detail's parameter of the same
            name.
        extra_filter: Optional query transform for entity-specific needs that
            don't fit the generic filters above -- e.g. deferring a large
            column (``TestRun``'s ``endpoint.last_token``).
        derived_fields: Set False for a response schema that serializes none of
            comments/tasks/tags. The default costs tag selectin loads plus up to
            3 grouped counts, and can re-add a joinedload ``related_fields`` deliberately left out
            (any one-hop relation carrying ``TagsMixin``, e.g. ``organization``).
            Also skips ``selectin_chains``, which is applied through the same
            call.

    Returns:
        Item with relationships loaded or None if not found

    Raises:
        ItemDeletedException: If item is soft-deleted and include_deleted is False
    """
    # Always check with deleted items first to differentiate not-found vs deleted
    builder = (
        QueryBuilder(db, model)
        .with_deleted()  # Always include deleted to check status
        .with_related(*(related_fields or ()))
        .with_organization_filter(organization_id)
        .with_project_filter(project_id)
        .with_visibility_filter(user_id)
    )
    if derived_fields:
        builder = builder.with_default_derived_field_loads(selectin_chains, derived_cascade)
    if extra_filter:
        builder = builder.with_custom_filter(extra_filter)
    item = builder.filter_by_id(item_id)

    # Use helper to check deletion status and raise exception if needed
    return _check_and_raise_if_deleted(item, model, item_id, include_deleted)


def get_items(
    db: Session,
    model: Type[T],
    skip: int = 0,
    limit: int = 100,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> List[T]:
    """Get multiple items with pagination, sorting, and filtering (no relationship loading)."""
    return (
        QueryBuilder(db, model)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_odata_filter(filter)
        .with_pagination(skip, limit)
        .with_sorting(sort_by, sort_order)
        .all()
    )


def get_items_detail(
    db: Session,
    model: Type[T],
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
    related_fields: tuple | list | None = None,
    selectin_chains: list | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    secondary_sort_by: str | None = None,
    secondary_sort_order: str = "asc",
    exclude_explorer_rows: bool = False,
    extra_filter: Callable[[Query], Query] | None = None,
    hydrate_filter: Callable[[Query], Query] | None = None,
    derived_cascade: Collection[str] | None = None,
) -> List[T]:
    """
    Get multiple items with explicitly declared relationships eagerly loaded,
    pagination, sorting, and filtering.

    Also always loads comment/task/file counts and tags for any model that has
    them -- see QueryBuilder.with_default_derived_field_loads for why.

    Args:
        related_fields: Pre-built ``include(...)`` load options -- e.g. a
            module-level ``_ENTITY_RELATED_FIELDS`` tuple (see
            ``crud/behavior.py`` for the pattern). Passed straight to
            ``with_related``, so multi-hop chains and ``cols=`` scoping work
            exactly as they would calling ``include()`` directly. Only what
            the caller's response schema actually serializes should be listed
            here.
        selectin_chains: Extra relationship-name chains to load with nested selectinload,
                        beyond the defaults above. Format: [["rel", "nested_rel"], ...]
        exclude_explorer_rows: Drop Explorer-owned rows. Only for models with an
                        ``explorer_row`` column (Test, TestSet).
        extra_filter: Optional row-selection query transform for entity-specific
            WHERE clauses the generic filters above don't cover -- e.g.
            ``Metric``'s target or ``TestRun``'s experiment/review
            filters. Applied only to the phase-1 id query, same scope as
            ``with_odata_filter`` -- once phase 1 has picked the page's ids,
            there is nothing left to filter in phase 2.
        hydrate_filter: Optional query transform applied only to the phase-2
            (eager-loaded) query, for loader-option tweaks that only make
            sense once the full row is being fetched -- e.g. ``TestRun``
            deferring ``Endpoint.last_token``. Applying a loader option like
            this to the id-only phase-1 query would be meaningless (or emit
            SQLAlchemy warnings), since that query never loads the relationship.
            Pair it with the same filter on ``count_items`` or the
            X-Total-Count header will disagree with the rows returned.
        derived_cascade: Relationships whose own comments/tasks/files/tags the
            response nests; see ``derived_field_load_options``. ``None`` loads
            them for every joined relationship that has them.

    Runs as two queries rather than one: a joinless query picks the page's IDs
    (filter + sort + LIMIT/OFFSET), then a second query eager-loads
    relationships scoped to just those IDs. Without this split, Postgres has
    to build every eager-loaded join for every matching row across the whole
    org before it can sort and cut down to `limit` -- for a model joined
    against a dozen tables, that cost scales with total matching rows, not
    with the page size actually returned.
    """
    ids_builder = (
        QueryBuilder(db, model)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_odata_filter(filter)
    )
    if exclude_explorer_rows:
        # Explorer-owned rows are listed through the /explorer API only.
        ids_builder = ids_builder.with_custom_filter(
            lambda q: q.filter(model.explorer_row.is_(False))
        )
    if extra_filter:
        ids_builder = ids_builder.with_custom_filter(extra_filter)
    ordered_ids = (
        ids_builder.with_sorting(
            sort_by,
            sort_order,
            secondary_sort_by=secondary_sort_by,
            secondary_sort_order=secondary_sort_order,
        )
        .with_pagination(skip, limit)
        .ids()
    )
    if not ordered_ids:
        return []

    builder = QueryBuilder(db, model).with_related(*(related_fields or ()))
    builder = builder.with_default_derived_field_loads(selectin_chains, derived_cascade)
    if hydrate_filter:
        builder = builder.with_custom_filter(hydrate_filter)
    items = (
        builder.with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .query.filter(model.id.in_(ordered_ids))
        .all()
    )

    # WHERE id IN (...) does not preserve order -- re-apply the phase-1 sort.
    items_by_id = {item.id: item for item in items}
    return [items_by_id[item_id] for item_id in ordered_ids if item_id in items_by_id]


def _require_tenant_context(model: Type[T], organization_id: str | None) -> None:
    """Refuse to create a tenant-owned row with no organization to own it."""
    exempt_models = ["User", "Organization", "Token"]
    if model.__name__ in exempt_models:
        return
    if "organization_id" in inspect(model).columns.keys() and not organization_id:
        raise ValueError(f"organization_id is required for creating {model.__name__}")


def create_item(
    db: Session,
    model: Type[T],
    item_data: Union[Dict[str, Any], BaseModel],
    organization_id: str | None = None,
    user_id: str | None = None,
    commit: bool = True,
) -> T:
    """
    Create a new item.

    Args:
        db: Database session
        model: SQLAlchemy model class
        item_data: Item data as dict or Pydantic model
        organization_id: Organization ID for tenant context
        user_id: User ID for tenant context
        commit: Whether to commit the transaction (default: True)

    Returns:
        Created database item

    Raises:
        ValueError: If organization_id or user_id is required but not provided
    """
    _require_tenant_context(model, organization_id)

    # Prepare data for creation using direct tenant context
    prepared_data = _prepare_item_data(model, item_data, organization_id, user_id)
    validate_foreign_references(db, model, prepared_data, organization_id, user_id)

    # Create item directly without session variable overhead
    return _create_db_item_with_transaction(db, model, prepared_data, commit=commit)


def stage_item(
    db: Session,
    model: Type[T],
    item_data: Union[Dict[str, Any], BaseModel],
    organization_id: str | None = None,
    user_id: str | None = None,
) -> T:
    """Validate and add an item to the session, leaving the flush to the caller.

    The same checks as :func:`create_item`, without the write. Stage a batch of rows
    and flush once, and SQLAlchemy sends the batch as one statement.

    The id is assigned here so the caller can wire up rows that reference it before
    anything is flushed. The row is not refreshed, so columns the caller did not
    supply, ``created_at`` among them, load on first access.
    """
    _require_tenant_context(model, organization_id)
    prepared_data = _prepare_item_data(model, item_data, organization_id, user_id)
    validate_foreign_references(db, model, prepared_data, organization_id, user_id)

    prepared_data.setdefault("id", uuid.uuid4())
    db_item = model(**prepared_data)
    db.add(db_item)
    return db_item


def update_item(
    db: Session,
    model: Type[T],
    item_id: uuid.UUID,
    item_data: Union[Dict[str, Any], BaseModel],
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[T]:
    """
    Update an existing item.

    Args:
        db: Database session
        model: SQLAlchemy model class
        item_id: ID of item to update
        item_data: Updated item data as dict or Pydantic model
        organization_id: Direct organization ID for tenant context
        user_id: Direct user ID for tenant context

    Returns:
        Updated database item or None if not found

    Raises:
        ValueError: If organization_id or user_id is required but not provided
    """
    # Check if model has organization_id field and it's required
    columns = inspect(model).columns.keys()
    model_name = model.__name__

    # Skip validation for models that don't require organization context
    exempt_models = ["User", "Organization", "Token"]
    if model_name not in exempt_models:
        if "organization_id" in columns and not organization_id:
            raise ValueError(f"organization_id is required for updating {model_name}")
    # Get existing item with direct tenant context
    db_item = get_item(db, model, item_id, organization_id, user_id)
    if db_item is None:
        return None

    # Prepare update data with tenant context
    update_data = _prepare_update_data(db, model, item_data)

    # Auto-populate tenant fields if provided (for updates that should update these fields)
    if organization_id is not None:
        columns = inspect(model).columns.keys()
        if "organization_id" in columns:
            org_uuid = safe_uuid_convert(organization_id)
            if org_uuid:
                update_data["organization_id"] = org_uuid
                logger.debug(
                    f"update_item - Auto-populating organization_id: '{organization_id}' for update"
                )

    if user_id is not None:
        columns = inspect(model).columns.keys()
        if "user_id" in columns:
            user_uuid = safe_uuid_convert(user_id)
            if user_uuid:
                update_data["user_id"] = user_uuid
                logger.debug(f"update_item - Auto-populating user_id: '{user_id}' for update")

    validate_foreign_references(db, model, update_data, organization_id, user_id)

    # Apply updates
    for key, value in update_data.items():
        if hasattr(db_item, key):
            setattr(db_item, key, value)

    # Flush and refresh to ensure we have updated values
    # Transaction commit is handled by the session context manager
    _flush_with_fk_guard(db, model)
    db.refresh(db_item)

    return db_item


def delete_item(
    db: Session,
    model: Type[T],
    item_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[T]:
    """
    Soft delete an item by setting deleted_at timestamp and return the deleted item.

    The item will still exist in the database but will be filtered
    out from normal queries. Use restore_item() to restore it.
    For permanent deletion, use hard_delete_item().

    Automatically cascades to configured child relationships (see config/cascade_config.py).
    For example, deleting a TestRun will automatically soft delete all its TestResults.

    Args:
        db: Database session
        model: SQLAlchemy model class
        item_id: ID of item to delete
        organization_id: Direct organization ID for tenant context
        user_id: Direct user ID for tenant context

    Returns:
        Soft-deleted database item or None if not found

    Raises:
        ValueError: If organization_id or user_id is required but not provided
    """
    from rhesis.backend.app.crud import cascade as cascade_service

    item = get_item_detail(db, model, item_id, organization_id, user_id)

    if not item:
        return None

    try:
        # Automatically cascade soft delete to configured child relationships
        cascade_service.cascade_soft_delete(db, model, item_id, organization_id)

        # Soft delete the parent item using the model's method
        item.soft_delete()
        db.commit()

        return item
    except Exception:
        db.rollback()
        raise


def bulk_delete_by_ids(
    db: Session,
    model: Type[T],
    item_ids: List[uuid.UUID],
    organization_id: str | None = None,
    user_id: str | None = None,
    owner_attr: Optional[str] = None,
    on_deleted: Optional[Callable[[List[uuid.UUID]], None]] = None,
) -> Dict[str, List[str]]:
    """
    Soft delete multiple items by ID in a single transaction.

    Generic bulk counterpart to delete_item(): instead of one round trip per
    id, resolves which ids exist/are visible, cascades and soft-deletes the
    whole batch with one UPDATE per table (see cascade_soft_delete_bulk()),
    and commits once. Use this instead of looping delete_item() per id when a
    resource needs a real bulk-delete endpoint -- a loop still opens one
    transaction per id and gains nothing over 25 individual requests.

    Args:
        db: Database session
        model: SQLAlchemy model class
        item_ids: IDs of items to delete
        organization_id: Organization ID for tenant filtering
        user_id: User ID for visibility filtering
        owner_attr: When set, additionally restricts deletion to rows where
            this column equals ``user_id`` -- for models with an owner-only
            (":own") delete rule that a ``visibility`` column can't express
            (e.g. TestRun: no visibility column, but only the creator may
            delete it). Ids that exist and are visible but fail this check
            are reported in "forbidden_ids" rather than silently skipped or
            deleted.
        on_deleted: Optional callback invoked once, after commit, with the
            list of ids actually deleted. Use this for bespoke post-delete
            side effects that should run once per batch rather than once per
            id (e.g. Test's test-set-attribute recompute, keyed by the
            *distinct* affected test sets, not by each deleted test).

    Returns:
        Dict with "deleted_ids" and "not_found_ids" (both lists of str ids),
        plus "forbidden_ids" when ``owner_attr`` is given.
    """
    from rhesis.backend.app.crud import cascade as cascade_service

    if not item_ids:
        result = {"deleted_ids": [], "not_found_ids": []}
        if owner_attr:
            result["forbidden_ids"] = []
        return result

    visible_ids = {
        row.id
        for row in QueryBuilder(db, model)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_custom_filter(lambda q: q.filter(model.id.in_(item_ids)))
        .all()
    }
    not_found_ids = [i for i in item_ids if i not in visible_ids]

    forbidden_ids = None
    if owner_attr:
        owned_ids = {
            row.id
            for row in QueryBuilder(db, model)
            .with_organization_filter(organization_id)
            .with_visibility_filter(user_id)
            .with_custom_filter(lambda q: q.filter(model.id.in_(item_ids)))
            .with_custom_filter(lambda q: q.filter(getattr(model, owner_attr) == user_id))
            .all()
        }
        deleted_ids = [i for i in item_ids if i in owned_ids]
        forbidden_ids = [i for i in item_ids if i in visible_ids and i not in owned_ids]
    else:
        deleted_ids = [i for i in item_ids if i in visible_ids]

    if deleted_ids:
        try:
            cascade_service.cascade_soft_delete_bulk(db, model, deleted_ids, organization_id)

            criteria = [model.id.in_(deleted_ids)]
            if organization_id and hasattr(model, "organization_id"):
                criteria.append(model.organization_id == organization_id)
            now = datetime.now(timezone.utc)
            bulk_update(
                db,
                model,
                criteria,
                {"deleted_at": now, "updated_at": now},
                synchronize_session=False,
            )

            db.commit()
        except Exception:
            db.rollback()
            raise

        if on_deleted:
            on_deleted(deleted_ids)

    result = {
        "deleted_ids": [str(i) for i in deleted_ids],
        "not_found_ids": [str(i) for i in not_found_ids],
    }
    if owner_attr:
        result["forbidden_ids"] = [str(i) for i in forbidden_ids]
    return result


def bulk_update(
    db: Session,
    model: Type[T],
    criteria: List[Any],
    values: Dict[Any, Any],
    synchronize_session: Union[str, bool] = "auto",
) -> List[uuid.UUID]:
    """UPDATE every ``model`` row matching ``criteria`` in one statement.

    Returns the ids of the rows it changed, so session hooks see which rows a
    bulk write touched; a legacy ``Query.update()`` only reports a count.
    Column ``onupdate`` defaults (``updated_at``) still apply. Does not sync
    unless asked and does not commit.
    """
    stmt = (
        sa_update(model)
        .where(*criteria)
        .values(values)
        .returning(model.id)
        .execution_options(synchronize_session=synchronize_session)
    )
    return list(db.scalars(stmt))


def bulk_delete(
    db: Session,
    model: Type[T],
    criteria: List[Any],
    synchronize_session: Union[str, bool] = "auto",
) -> List[uuid.UUID]:
    """DELETE every ``model`` row matching ``criteria`` in one statement.

    Returns the ids of the deleted rows; see :func:`bulk_update`. Does not commit.
    """
    stmt = (
        sa_delete(model)
        .where(*criteria)
        .returning(model.id)
        .execution_options(synchronize_session=synchronize_session)
    )
    return list(db.scalars(stmt))


def get_deleted_items(
    db: Session,
    model: Type[T],
    skip: int = 0,
    limit: int = 100,
    sort_by: str = "deleted_at",
    sort_order: str = "desc",
    organization_id: str | None = None,
    user_id: str | None = None,
) -> List[T]:
    """
    Get only soft-deleted items.

    Args:
        db: Database session
        model: SQLAlchemy model class
        skip: Number of records to skip
        limit: Maximum number of records to return
        sort_by: Field to sort by (default: deleted_at)
        sort_order: Sort order (default: desc)
        organization_id: Organization ID for filtering
        user_id: User ID for filtering

    Returns:
        List of soft-deleted items
    """
    return (
        QueryBuilder(db, model)
        .only_deleted()
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_pagination(skip, limit)
        .with_sorting(sort_by, sort_order)
        .all()
    )


def restore_item(
    db: Session,
    model: Type[T],
    item_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[T]:
    """
    Restore a soft-deleted item.

    Automatically cascades to configured child relationships (see config/cascade_config.py).
    For example, restoring a TestRun will automatically restore all its TestResults.

    Args:
        db: Database session
        model: SQLAlchemy model class
        item_id: ID of the item to restore
        organization_id: Organization ID for filtering
        user_id: User ID for filtering

    Returns:
        Restored item or None if not found
    """
    from rhesis.backend.app.crud import cascade as cascade_service

    # Get the item, including deleted ones
    item = get_item(db, model, item_id, organization_id, user_id, include_deleted=True)

    if item and item.deleted_at:
        try:
            # Restore the parent item
            item.restore()

            # Automatically cascade restore to configured child relationships
            cascade_service.cascade_restore(db, model, item_id, organization_id)

            db.commit()
            db.refresh(item)
        except Exception:
            db.rollback()
            raise

    return item


def hard_delete_item(
    db: Session,
    model: Type[T],
    item_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> bool:
    """
    Permanently delete a soft-deleted item from the database.

    Only rows already in the recycle bin qualify; a live row is left alone and
    reported as not found. WARNING: This cannot be undone.

    Args:
        db: Database session
        model: SQLAlchemy model class
        item_id: ID of the item to delete
        organization_id: Organization ID for filtering
        user_id: User ID for filtering

    Returns:
        True if deleted, False if not found or not soft-deleted
    """
    item = get_item(db, model, item_id, organization_id, user_id, include_deleted=True)

    if not item or item.deleted_at is None:
        return False

    db.delete(item)
    db.commit()
    return True


def count_items(
    db: Session,
    model: Type[T],
    filter: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    exclude_explorer_rows: bool = False,
    extra_filter: Callable[[Query], Query] | None = None,
) -> int:
    """Get the total count of items matching filters (without pagination).

    ``exclude_explorer_rows`` must match the list endpoint's own filtering, otherwise
    the count and the returned page disagree.

    ``extra_filter``: same row-selection query transform accepted by
    ``get_items_detail`` -- pass the same one here so the count matches the
    page it's counting.
    """
    builder = (
        QueryBuilder(db, model)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_odata_filter(filter)
    )
    if exclude_explorer_rows:
        # Explorer-owned rows are listed through the /explorer API only.
        builder = builder.with_custom_filter(lambda q: q.filter(model.explorer_row.is_(False)))
    if extra_filter:
        builder = builder.with_custom_filter(extra_filter)
    return builder.count()


# ============================================================================
# Advanced CRUD Operations
# ============================================================================


def _build_search_filters_for_model(model: Type[T], search_data: Dict[str, Any]) -> List:
    """Build search filters based on model type and search data."""
    search_filters = []
    columns = inspect(model).columns.keys()

    # Always include organization_id in search if available
    if "organization_id" in columns and "organization_id" in search_data:
        search_filters.append(model.organization_id == search_data["organization_id"])

    # Handle model-specific identifying fields
    if model.__name__ == "TypeLookup":
        # TypeLookup requires both type_name and type_value
        if "type_name" in search_data and "type_value" in search_data:
            search_filters.extend(
                [
                    model.type_name == search_data["type_name"],
                    model.type_value == search_data["type_value"],
                ]
            )
    elif "content" in columns:
        # Models using content as identifier. Keyed on a mapped column, not
        # hasattr: Test exposes `content` as a hybrid property proxying its
        # prompt, so hasattr sent it down this branch even though there is no
        # content column to filter on.
        if "content" in search_data:
            search_filters.append(model.content == search_data["content"])

        # For Prompt models, also consider expected_response as part of the unique identifier
        # This prevents reusing prompts with same content but different expected responses
        if model.__name__ == "Prompt" and "expected_response" in search_data:
            # Handle both None and actual string values for expected_response
            expected_response = search_data["expected_response"]
            if expected_response is None:
                search_filters.append(model.expected_response.is_(None))
            else:
                search_filters.append(model.expected_response == expected_response)
    else:
        # Standard models using common identifying fields
        for field in IDENTIFYING_FIELDS:
            if field in search_data and field in columns and search_data[field]:
                search_filters.append(getattr(model, field) == search_data[field])

    return search_filters


def _has_identifying_field(model: Type[T], search_data: Dict[str, Any]) -> bool:
    """Whether search_data can actually identify a specific row of this model.

    ``_build_search_filters_for_model`` always prepends an organization_id predicate,
    so a non-empty filter list is not evidence that we can pick out one row. Reusing
    the filter count as that evidence means a blank name matches the org's first row
    and silently returns an unrelated entity.

    The branching here must stay identical to ``_build_search_filters_for_model``.
    If this function reports that a row is identifiable via a field the filter
    builder never turns into a predicate, the lookup runs on the organization
    predicate alone and ``.first()`` returns an unrelated row — the exact failure
    this guard exists to prevent.
    """
    columns = inspect(model).columns.keys()

    if model.__name__ == "TypeLookup":
        return bool(search_data.get("type_name")) and bool(search_data.get("type_value"))
    if "content" in columns:
        return bool(search_data.get("content"))
    return any(field in columns and search_data.get(field) for field in IDENTIFYING_FIELDS)


def get_or_create_entity(
    db: Session,
    model: Type[T],
    entity_data: Union[Dict[str, Any], BaseModel],
    organization_id: str | None = None,
    user_id: str | None = None,
    commit: bool = True,
) -> T:
    """
    Get or create an entity based on identifying fields.

    Attempts to find an existing entity using unique identifying fields before creating a new one.
    Always includes organization_id in the lookup if the model supports it.

    Args:
        db: Database session
        model: SQLAlchemy model class
        entity_data: Entity data as dict or Pydantic model
        organization_id: Direct organization ID for tenant context
        user_id: Direct user ID for tenant context
        commit: Whether to commit the transaction when creating (default: True)

    Returns:
        Existing or newly created entity
    """
    # Convert to dict for processing
    search_data = _convert_pydantic_to_dict(entity_data)

    # Build base query with direct tenant context
    query = (
        QueryBuilder(db, model)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
    )

    # Try to find by ID first if provided
    if "id" in search_data and search_data["id"]:
        search_filters = _build_search_filters_for_model(model, search_data)
        db_entity = query.with_custom_filter(
            lambda q: q.filter(model.id == search_data["id"], *search_filters)
        ).first()
        if db_entity:
            return db_entity

    # Build search filters for other identifying fields
    search_filters = _build_search_filters_for_model(model, search_data)

    # Only reuse an existing row when the data actually identifies one. Counting
    # search_filters is not enough: the organization predicate is always present, so
    # a blank name would match the org's first row and return an unrelated entity.
    if _has_identifying_field(model, search_data):
        db_entity = query.with_custom_filter(lambda q: q.filter(*search_filters)).first()
        if db_entity:
            return db_entity

    # Create new entity if not found using direct tenant context
    return create_item(db, model, entity_data, organization_id, user_id, commit=commit)


# ============================================================================
# Specialized Helper Functions
# ============================================================================


def get_or_create_status(
    db: Session,
    name: str,
    entity_type,
    description: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    commit: bool = True,
) -> Status:
    """Get or create a status with the specified name, entity type, and optional description."""
    # Handle EntityType enum or string
    entity_type_value = entity_type.value if hasattr(entity_type, "value") else entity_type

    # Get or create the entity type lookup
    entity_type_lookup = get_or_create_type_lookup(
        db=db,
        type_name="EntityType",
        type_value=entity_type_value,
        organization_id=organization_id,
        user_id=user_id,
        commit=commit,
    )

    # Try to find existing status
    query = (
        QueryBuilder(db, Status)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_custom_filter(
            lambda q: q.filter(Status.name == name, Status.entity_type_id == entity_type_lookup.id)
        )
    )

    existing_status = query.first()
    if existing_status:
        return existing_status

    # Prepare status data
    status_data = {"name": name, "entity_type_id": entity_type_lookup.id}

    # Add description only if provided
    if description is not None:
        status_data["description"] = description

    # Create new status
    return create_item(
        db=db,
        model=Status,
        item_data=status_data,
        organization_id=organization_id,
        user_id=user_id,
        commit=commit,
    )


def get_or_create_type_lookup(
    db: Session,
    type_name: str,
    type_value: str,
    organization_id: str | None = None,
    user_id: str | None = None,
    commit: bool = True,
    description: str | None = None,
) -> TypeLookup:
    """Get or create a type lookup with the specified type_name and type_value."""

    # Try to find existing type lookup
    query = (
        QueryBuilder(db, TypeLookup)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_custom_filter(
            lambda q: q.filter(
                TypeLookup.type_name == type_name, TypeLookup.type_value == type_value
            )
        )
    )

    try:
        existing_type = query.first()
        if existing_type:
            return existing_type
    except Exception as query_error:
        logger.error("get_or_create_type_lookup - Error querying existing type: %s", query_error)
        raise

    # Create new type lookup
    try:
        item_data = {"type_name": type_name, "type_value": type_value}
        if description is not None:
            item_data["description"] = description

        result = create_item(
            db=db,
            model=TypeLookup,
            item_data=item_data,
            organization_id=organization_id,
            user_id=user_id,
            commit=commit,
        )
        return result
    except Exception as create_error:
        logger.error("get_or_create_type_lookup - Error creating new type: %s", create_error)
        raise


def get_or_create_topic(
    db: Session,
    name: str,
    entity_type: str | None = None,
    description: str | None = None,
    status: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    commit: bool = True,
) -> Topic:
    """Get or create a topic with optional entity type, description, and status."""
    # Prepare topic data - only include non-None values
    topic_data = {"name": name}

    # Add description only if provided
    if description is not None:
        topic_data["description"] = description

    # Add entity type if provided
    if entity_type:
        entity_type_lookup = get_or_create_type_lookup(
            db=db,
            type_name="EntityType",
            type_value=entity_type,
            organization_id=organization_id,
            user_id=user_id,
            commit=commit,
        )
        topic_data["entity_type_id"] = entity_type_lookup.id

    # Add status if provided
    if status:
        status_obj = get_or_create_status(
            db=db,
            name=status,
            entity_type=EntityType.GENERAL,
            organization_id=organization_id,
            user_id=user_id,
            commit=commit,
        )
        topic_data["status_id"] = status_obj.id

    # Use get_or_create_entity for consistent lookup logic
    return get_or_create_entity(db, Topic, topic_data, organization_id, user_id, commit=commit)


def get_or_create_category(
    db: Session,
    name: str,
    entity_type: str | None = None,
    description: str | None = None,
    status: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    commit: bool = True,
) -> Category:
    """Get or create a category with optional entity type, description, and status."""
    # Prepare category data - only include non-None values
    category_data = {"name": name}

    # Add description only if provided
    if description is not None:
        category_data["description"] = description

    # Add entity type if provided
    if entity_type:
        entity_type_lookup = get_or_create_type_lookup(
            db=db,
            type_name="EntityType",
            type_value=entity_type,
            organization_id=organization_id,
            user_id=user_id,
            commit=commit,
        )
        category_data["entity_type_id"] = entity_type_lookup.id

    # Add status if provided
    if status:
        status_obj = get_or_create_status(
            db=db,
            name=status,
            entity_type=EntityType.GENERAL,
            organization_id=organization_id,
            user_id=user_id,
            commit=commit,
        )
        category_data["status_id"] = status_obj.id

    # Use get_or_create_entity for consistent lookup logic
    return get_or_create_entity(
        db, Category, category_data, organization_id, user_id, commit=commit
    )


def get_or_create_requirement(
    db: Session,
    name: str,
    description: str | None = None,
    status: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    commit: bool = True,
) -> Requirement:
    """Get or create a requirement with optional description and status."""
    # Prepare requirement data - only include non-None values
    requirement_data = {"name": name}

    # Add description only if provided
    if description is not None:
        requirement_data["description"] = description

    # Add status if provided
    if status:
        status_obj = get_or_create_status(
            db=db,
            name=status,
            entity_type=EntityType.GENERAL,
            organization_id=organization_id,
            user_id=user_id,
            commit=commit,
        )
        requirement_data["status_id"] = status_obj.id

    # Use get_or_create_entity for consistent lookup logic
    return get_or_create_entity(
        db, Requirement, requirement_data, organization_id, user_id, commit=commit
    )


def create_default_rhesis_model(
    db: Session,
    provider_value: str,
    model_name: str,
    name: str,
    description: str,
    icon: str,
    organization_id: str,
    user_id: str,
    model_type: str = "language",
    commit: bool = False,
) -> Model:
    """
    Create a default Rhesis-hosted model (e.g. Rhesis, Rhesis Embedding, Polyphemus).

    Centralizes the creation logic for protected system models used during onboarding
    and data migrations.

    Args:
        db: Database session
        provider_value: Provider type value (e.g. "rhesis", "polyphemus")
        model_name: Model identifier (e.g. "default")
        name: Human-readable display name
        description: Description of the model
        icon: Icon identifier for the frontend
        organization_id: Organization ID to associate with the model
        user_id: User ID to associate with the model
        model_type: One of "language" or "embedding" (default: "language")
        commit: Whether to commit the transaction (default: False)

    Returns:
        The created or existing Model instance
    """
    provider_type = get_or_create_type_lookup(
        db=db,
        type_name="ProviderType",
        type_value=provider_value,
        organization_id=organization_id,
        user_id=user_id,
        commit=False,
    )

    available_status = get_or_create_status(
        db=db,
        name="Available",
        entity_type=EntityType.MODEL,
        description="Model is ready and can be used",
        organization_id=organization_id,
        user_id=user_id,
        commit=False,
    )

    model_data = {
        "name": name,
        "model_name": model_name,
        "model_type": model_type,
        "description": description,
        "icon": icon,
        "provider_type_id": provider_type.id,
        "status_id": available_status.id,
        "key": "",
        "endpoint": None,
        "is_protected": True,
        "user_id": uuid.UUID(str(user_id)),
        "owner_id": uuid.UUID(str(user_id)),
    }

    return get_or_create_entity(
        db=db,
        model=Model,
        entity_data=model_data,
        organization_id=organization_id,
        user_id=user_id,
        commit=commit,
    )


def validate_same_project(*entities: Any) -> None:
    """
    Validate that all supplied ORM instances belong to the same project scope.

    Raises ``ValueError`` when two or more non-NULL ``project_id`` values differ,
    which would create a cross-project association and break project isolation.

    NULL ``project_id`` (org-wide entity) is compatible with every project — those
    rows were created before project containers were introduced and remain visible
    inside any project view.

    Usage::

        validate_same_project(test, test_set)
        validate_same_project(*tags)

    Args:
        *entities: ORM model instances to check.  Instances without a
            ``project_id`` attribute are silently skipped.

    Raises:
        ValueError: If two or more entities have conflicting non-NULL project_ids.
    """
    seen: set = set()
    for entity in entities:
        pid = getattr(entity, "project_id", None)
        if pid is not None:
            seen.add(str(pid))
    if len(seen) > 1:
        raise ValueError(
            f"Cannot associate entities from different projects: {sorted(seen)}. "
            "All associated entities must belong to the same project or be org-wide "
            "(project_id = NULL)."
        )
