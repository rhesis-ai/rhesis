"""CRUD operations for metrics and their requirement/test-set associations.

Import the functions directly::

    from rhesis.backend.app.crud.metric import get_metrics
"""

import logging
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Union
from uuid import UUID

from sqlalchemy import delete, select, tuple_
from sqlalchemy.orm import Query, Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.schemas.metric import default_judge_class, metric_type_of
from rhesis.backend.app.utils.crud_utils import (
    create_item,
    delete_item,
    get_item,
    get_item_detail,
    get_items_detail,
    update_item,
)
from rhesis.backend.app.utils.hidden_rows import is_current_metric, is_kept_in_file
from rhesis.backend.app.utils.query_utils import QueryBuilder, include

logger = logging.getLogger(__name__)


# Metric CRUD
# Relationships serialized by schemas.MetricDetail. with_related picks joinedload
# for many-to-one (metric_type, ...) and selectinload for the many-to-many
# (requirements) -- joinedload on an M2M would cartesian-product the rows.
# status/assignee/owner/user/organization/project/test_sets: unused, excluded.
_METRIC_RELATED_FIELDS = (
    include(models.Metric.metric_type),
    include(models.Metric.model),
    include(models.Metric.backend_type),
    include(models.Metric.saved_target),
    # requirements serializes as RequirementReference, which reads counts/tags;
    # with_default_derived_field_loads only cascades tags into many-to-one
    # relations, so the tags chain is explicit to avoid an N+1 per requirement.
    # Counts come from its BatchCounts option, which reaches loaded M2M rows too.
    include(models.Metric.requirements),
    include(
        models.Metric.requirements, models.Requirement._tags_relationship, models.TaggedItem.tag
    ),
)


def get_metric(
    db: Session, metric_id: uuid.UUID, organization_id: str, user_id: str | None = None
) -> Optional[models.Metric]:
    """Get a specific metric by ID with its related objects, including many-to-many relationships.

    Raises ``ItemDeletedException`` for a soft-deleted metric, same as every other
    entity's single-item fetch.
    """
    return get_item_detail(
        db,
        models.Metric,
        metric_id,
        organization_id=organization_id,
        user_id=user_id,
        related_fields=_METRIC_RELATED_FIELDS,
    )


def get_metrics_by_ids(
    db: Session, organization_id: str, metric_ids: List[str]
) -> List[models.Metric]:
    """The organization's live metrics among *metric_ids*."""
    if not metric_ids:
        return []
    return (
        db.query(models.Metric)
        .filter(
            models.Metric.organization_id == organization_id,
            models.Metric.deleted_at.is_(None),
            models.Metric.id.in_(metric_ids),
        )
        .all()
    )


def get_metric_by_name(db: Session, organization_id: str, name: str) -> Optional[models.Metric]:
    """The organization's live metric called *name*, if it has one.

    A garak detector metric is named after its detector class, which is how an
    import finds the one an earlier import made rather than creating a second.
    A metric the owner deleted is not one of them, and needs no filter here: the
    listener in ``models/soft_delete_events.py`` drops soft-deleted rows from
    every ``db.query()``.
    """
    return (
        db.query(models.Metric)
        .filter(
            models.Metric.organization_id == organization_id,
            models.Metric.name == name,
        )
        .first()
    )


def get_metric_versions(
    db: Session, project_id: uuid.UUID, hashes: Sequence[str]
) -> List[models.Metric]:
    """The project's metrics defined in files with these hashes, deleted ones too: a version
    is one row for good."""
    return (
        QueryBuilder(db, models.Metric)
        .with_deleted()
        .with_custom_filter(
            lambda q: q.filter(
                models.Metric.project_id == project_id, models.Metric.content_hash.in_(hashes)
            )
        )
        .all()
    )


def get_files_of_metrics(
    db: Session, organization_id: str, metric_ids: Sequence[uuid.UUID]
) -> Dict[uuid.UUID, Dict[str, Any]]:
    """The ``file_source`` of each of these metrics that a file defines. Of two files with the
    same metric, one is named."""
    links = models.test_set_metric_association
    rows = (
        db.query(models.Metric.id, models.TestSet.file_source)
        .join(links, links.c.metric_id == models.Metric.id)
        .join(models.TestSet, models.TestSet.id == links.c.test_set_id)
        .filter(
            models.Metric.id.in_(metric_ids),
            models.Metric.content_hash.is_not(None),
            models.Metric.organization_id == organization_id,
            is_kept_in_file(),
        )
        .order_by(models.TestSet.key.desc())
    )
    return dict(rows.all())


def metric_list_filter(target: str | None = None) -> Callable[[Query], Query]:
    """The rows ``GET /metrics`` shows: no version of a file's metric that is out of use, and
    only the asked targets."""
    by_target = metric_target_filter(target)

    def _filter(query: Query) -> Query:
        query = query.filter(is_current_metric())
        return by_target(query) if by_target else query

    return _filter


def metric_target_filter(target: str | None):
    """Build a query transform keeping metrics whose target is one of a comma-separated list
    of target kinds (``turn,conversation``).

    Returns None when there's nothing to filter, so callers can pass the result straight
    through as get_items_detail's extra_filter without an extra None-check.
    """
    kinds = [k.strip() for k in (target or "").split(",") if k.strip()]
    if not kinds:
        return None

    def _filter(q):
        return q.filter(models.Metric.config["target"]["on"].astext.in_(kinds))

    return _filter


def get_metrics(
    db: Session,
    skip: int = 0,
    limit: int = 20,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
    target: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> List[models.Metric]:
    """Get all metrics with their related objects, including many-to-many relationships."""
    return get_items_detail(
        db,
        models.Metric,
        skip,
        limit,
        sort_by,
        sort_order,
        filter,
        related_fields=_METRIC_RELATED_FIELDS,
        organization_id=organization_id,
        user_id=user_id,
        extra_filter=metric_list_filter(target),
    )


def get_metric_target_traits(db: Session, search: str | None = None) -> List[Any]:
    """Every live metric whose name holds ``search`` (any case), by name, with only the
    columns that decide which targets it can take."""
    query = db.query(
        models.Metric.id,
        models.Metric.name,
        models.Metric.class_name,
        models.Metric.ground_truth_required,
        models.Metric.evaluation_prompt,
        models.Metric.evaluation_steps,
        models.Metric.reasoning,
        models.Metric.evaluation_examples,
        models.Metric.score_type,
    ).filter(models.Metric.deleted_at.is_(None), is_current_metric())
    if search and search.strip():
        query = query.filter(models.Metric.name.icontains(search.strip(), autoescape=True))
    return query.order_by(models.Metric.name, models.Metric.id).all()


def get_metrics_in_order(
    db: Session, metric_ids: List[UUID], organization_id: str, user_id: str | None = None
) -> List[models.Metric]:
    """The metrics among ``metric_ids`` with what MetricDetail serializes, in that order."""
    if not metric_ids:
        return []
    found = get_items_detail(
        db,
        models.Metric,
        0,
        len(metric_ids),
        related_fields=_METRIC_RELATED_FIELDS,
        organization_id=organization_id,
        user_id=user_id,
        extra_filter=lambda q: q.filter(models.Metric.id.in_(metric_ids)),
    )
    by_id = {metric.id: metric for metric in found}
    return [by_id[i] for i in metric_ids if i in by_id]


def _set_metric_type(
    db: Session,
    metric_dict: Dict[str, Any],
    stored: Optional[models.Metric],
    organization_id: str,
    user_id: str,
) -> None:
    """Set the type from the metric's class and backend. One the caller sent counts only where
    the classes aren't known (a core install)."""
    from rhesis.backend.app.utils.crud_utils import get_or_create_type_lookup

    sent = metric_dict.pop("metric_type", None)
    decides = {"class_name", "backend_type_id", "metric_type_id"}
    if stored is not None and not sent and not decides & set(metric_dict):
        return
    class_name = metric_dict.get("class_name") or getattr(stored, "class_name", None)
    backend_id = metric_dict.get("backend_type_id") or getattr(stored, "backend_type_id", None)
    backend = (
        db.query(models.TypeLookup.type_value)
        .filter(
            models.TypeLookup.id == backend_id,
            models.TypeLookup.organization_id == organization_id,
        )
        .scalar()
        if backend_id
        else None
    )
    try:
        value = metric_type_of(class_name, backend)
    except ImportError:
        value = sent
    if not value:
        return
    metric_dict["metric_type_id"] = get_or_create_type_lookup(
        db=db,
        type_name="MetricType",
        type_value=value,
        organization_id=organization_id,
        user_id=user_id,
        commit=False,
    ).id


def _preprocess_metric_data(
    db: Session,
    metric: Union[schemas.MetricCreate, schemas.MetricUpdate],
    organization_id: str,
    user_id: str,
    stored: Optional[models.Metric] = None,
) -> Dict[str, Any]:
    """Preprocess metric data from SDK to convert string types to IDs. ``stored`` is the metric
    an update changes."""
    from rhesis.backend.app.constants import EntityType
    from rhesis.backend.app.utils.crud_utils import get_or_create_status, get_or_create_type_lookup

    try:
        # Convert to dict.  For updates exclude both unset and None-valued
        # fields so that null values from the frontend don't overwrite existing
        # data (mirrors how update_item handles Pydantic models).
        is_update = isinstance(metric, schemas.MetricUpdate)
        if hasattr(metric, "model_dump"):
            metric_dict = metric.model_dump(exclude_unset=is_update, exclude_none=is_update)
        else:
            metric_dict = metric.dict(exclude_unset=is_update, exclude_none=is_update)
        # An explicit null model_id is the one null kept: it puts the metric back on the
        # default model.
        if is_update and "model_id" in metric.model_fields_set and metric.model_id is None:
            metric_dict["model_id"] = None
        # So is an explicit null saved_target_id: it detaches the metric from its saved target.
        if (
            is_update
            and "saved_target_id" in metric.model_fields_set
            and metric.saved_target_id is None
        ):
            metric_dict["saved_target_id"] = None
        # Resolved to saved_target_id by the route.
        metric_dict.pop("saved_target_name", None)
    except Exception as e:
        logger.error(f"Failed to convert metric to dict: {e}")
        raise

    try:
        # Handle backend_type string -> backend_type_id (SDK approach)
        # Only convert if string is provided AND ID is not already set
        if (
            "backend_type" in metric_dict
            and metric_dict["backend_type"]
            and not metric_dict.get("backend_type_id")
        ):
            backend_type = get_or_create_type_lookup(
                db=db,
                type_name="BackendType",
                type_value=metric_dict["backend_type"],
                organization_id=organization_id,
                user_id=user_id,
                commit=False,
            )
            metric_dict["backend_type_id"] = backend_type.id

        # Always remove the string field to avoid conflicts with the database model
        if "backend_type" in metric_dict:
            del metric_dict["backend_type"]

        # Only set defaults for creates, not updates
        if not is_update:
            # Set class_name based on score_type if not provided
            if not metric_dict.get("class_name"):
                class_name = default_judge_class(metric_dict.get("score_type"))
                if class_name:
                    metric_dict["class_name"] = class_name

            # Ensure we have a status_id if not provided
            if not metric_dict.get("status_id"):
                status = get_or_create_status(
                    db=db,
                    name="Active",  # Default status
                    entity_type=EntityType.METRIC,
                    organization_id=organization_id,
                    user_id=user_id,
                    commit=False,
                )
                metric_dict["status_id"] = status.id

        _set_metric_type(db, metric_dict, stored, organization_id, user_id)
        return metric_dict

    except Exception as e:
        logger.error(f"Error during metric preprocessing: {e}", exc_info=True)
        raise


def create_metric(
    db: Session,
    metric: schemas.MetricCreate,
    organization_id: str | None = None,
    user_id: str | None = None,
    content_hash: str | None = None,
) -> models.Metric:
    """Create a new metric. ``content_hash`` marks a version of one defined in a file."""

    try:
        # Preprocess SDK data: convert string types to IDs
        metric_data = _preprocess_metric_data(db, metric, organization_id, user_id)
        metric_data["content_hash"] = content_hash

        # Create the metric
        result = create_item(db, models.Metric, metric_data, organization_id, user_id)
        return result

    except Exception as e:
        logger.error(
            f"Failed to create metric '{getattr(metric, 'name', 'Unknown')}': {e}", exc_info=True
        )
        raise


#: Not part of a metric's version: see ``services/content_hash.py``.
_METRIC_LABELS = {"description", "explanation"}


def update_metric(
    db: Session,
    metric_id: uuid.UUID,
    metric: schemas.MetricUpdate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.Metric]:
    """Update a metric."""
    stored = get_item(db, models.Metric, metric_id, organization_id, user_id)
    metric_data = _preprocess_metric_data(db, metric, organization_id, user_id, stored)
    db_metric = update_item(db, models.Metric, metric_id, metric_data, organization_id, user_id)
    if db_metric and db_metric.content_hash and metric.model_fields_set - _METRIC_LABELS:
        db_metric.content_hash = None  # no longer the file's version: the next sync makes it again
    return db_metric


def delete_metric(
    db: Session, metric_id: uuid.UUID, organization_id: str, user_id: str
) -> Optional[models.Metric]:
    """Delete a metric"""
    return delete_item(
        db, models.Metric, metric_id, organization_id=organization_id, user_id=user_id
    )


def add_requirement_to_metric(
    db: Session,
    metric_id: UUID,
    requirement_id: UUID,
    user_id: UUID,
    organization_id: UUID,
    from_file: bool = False,
) -> bool:
    """Add a requirement to a metric.

    Args:
        db: Database session
        metric_id: ID of the metric
        requirement_id: ID of the requirement to add
        user_id: ID of the user performing the operation
        organization_id: ID of the organization

    Returns:
        bool: True if the requirement was added, False if it was already associated
    """
    # Verify the metric exists AND belongs to the organization (SECURITY CRITICAL)
    metric = get_item(db, models.Metric, metric_id, organization_id)
    if not metric:
        raise ValueError(f"Metric with id {metric_id} not found or not accessible")

    # Verify the requirement exists AND belongs to the organization (SECURITY CRITICAL)
    requirement = get_item(db, models.Requirement, requirement_id, organization_id)
    if not requirement:
        raise ValueError(f"Requirement with id {requirement_id} not found or not accessible")

    # Check if the association already exists
    existing = (
        db.query(models.requirement_metric_association)
        .filter(
            models.requirement_metric_association.c.metric_id == metric_id,
            models.requirement_metric_association.c.requirement_id == requirement_id,
            models.requirement_metric_association.c.organization_id == organization_id,
        )
        .first()
    )

    if existing:
        return False

    # Create the association
    db.execute(
        models.requirement_metric_association.insert().values(
            metric_id=metric_id,
            requirement_id=requirement_id,
            user_id=user_id,
            organization_id=organization_id,
            from_file=from_file,
        )
    )

    # Transaction commit is handled by the session context manager
    return True


def remove_requirement_from_metric(
    db: Session, metric_id: UUID, requirement_id: UUID, organization_id: UUID
) -> bool:
    """Remove a requirement from a metric.

    Args:
        db: Database session
        metric_id: ID of the metric
        requirement_id: ID of the requirement to remove
        organization_id: ID of the organization

    Returns:
        bool: True if the requirement was removed, False if it wasn't associated
    """
    # Verify the metric exists AND belongs to the organization (SECURITY CRITICAL)
    metric = get_item(db, models.Metric, metric_id, organization_id)
    if not metric:
        raise ValueError(f"Metric with id {metric_id} not found or not accessible")

    # Verify the requirement exists AND belongs to the organization (SECURITY CRITICAL)
    requirement = get_item(db, models.Requirement, requirement_id, organization_id)
    if not requirement:
        raise ValueError(f"Requirement with id {requirement_id} not found or not accessible")

    association = models.requirement_metric_association
    removed = db.execute(
        delete(association)
        .where(
            association.c.metric_id == metric_id,
            association.c.requirement_id == requirement_id,
            association.c.organization_id == organization_id,
        )
        .returning(association.c.requirement_id)
    ).all()

    # Transaction commit is handled by the session context manager
    return len(removed) > 0


def get_all_requirement_metrics(db: Session, requirement_id: UUID) -> List[models.Metric]:
    links = models.requirement_metric_association
    return (
        db.query(models.Metric)
        .join(links, links.c.metric_id == models.Metric.id)
        .filter(links.c.requirement_id == requirement_id)
        .all()
    )


def unlink_metrics_no_file_gives(db: Session, project_id: UUID, given: Dict[str, Set[str]]) -> None:
    """Take back the links that syncs made for the project's requirements, besides *given*: the
    metrics each requirement gets from the files there are now."""
    links = models.requirement_metric_association
    made = db.execute(
        select(links.c.requirement_id, links.c.metric_id)
        .join(models.Requirement, models.Requirement.id == links.c.requirement_id)
        .where(links.c.from_file, models.Requirement.project_id == project_id)
    )
    gone = [row for row in made if str(row.metric_id) not in given.get(str(row.requirement_id), ())]
    if gone:
        db.execute(delete(links).where(tuple_(links.c.requirement_id, links.c.metric_id).in_(gone)))


def get_metric_requirements(
    db: Session,
    metric_id: UUID,
    organization_id: str,
    skip: int = 0,
    limit: int = 20,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
) -> List[models.Requirement]:
    """Get all requirements associated with a metric.

    Args:
        db: Database session
        metric_id: ID of the metric
        organization_id: ID of the organization (SECURITY CRITICAL)
        skip: Number of records to skip
        limit: Maximum number of records to return
        sort_by: Field to sort by
        sort_order: Sort order (asc/desc)
        filter: OData filter string

    Returns:
        List of requirements associated with the metric
    """
    # Verify the metric exists AND belongs to the organization (SECURITY CRITICAL)
    metric = get_item(db, models.Metric, metric_id, organization_id)
    if not metric:
        raise ValueError(f"Metric with id {metric_id} not found or not accessible")

    return (
        QueryBuilder(db, models.Requirement)
        .with_related(include(models.Requirement.user))
        .with_default_derived_field_loads()
        .with_organization_filter(organization_id)
        .with_custom_filter(
            lambda q: q.join(models.requirement_metric_association).filter(
                models.requirement_metric_association.c.metric_id == metric_id
            )
        )
        .with_odata_filter(filter)
        .with_pagination(skip, limit)
        .with_sorting(sort_by, sort_order)
        .all()
    )


def get_requirement_metrics(
    db: Session,
    requirement_id: UUID,
    organization_id: str,
    skip: int = 0,
    limit: int = 20,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
) -> List[models.Metric]:
    """Get all metrics associated with a requirement.

    Args:
        db: Database session
        requirement_id: ID of the requirement
        organization_id: ID of the organization (SECURITY CRITICAL)
        skip: Number of records to skip
        limit: Maximum number of records to return
        sort_by: Field to sort by
        sort_order: Sort order (asc/desc)
        filter: OData filter string

    Returns:
        List of metrics associated with the requirement
    """
    # Verify the requirement exists AND belongs to the organization (SECURITY CRITICAL)
    requirement = get_item(db, models.Requirement, requirement_id, organization_id)
    if not requirement:
        raise ValueError(f"Requirement with id {requirement_id} not found or not accessible")

    return (
        QueryBuilder(db, models.Metric)
        .with_related(include(models.Metric.metric_type), include(models.Metric.backend_type))
        .with_default_derived_field_loads()
        .with_organization_filter(organization_id)
        .with_custom_filter(
            lambda q: q.join(models.requirement_metric_association).filter(
                models.requirement_metric_association.c.requirement_id == requirement_id
            )
        )
        .with_odata_filter(filter)
        .with_pagination(skip, limit)
        .with_sorting(sort_by, sort_order)
        .all()
    )


# Test Set Metric CRUD
def get_test_set_metrics(
    db: Session, test_set_id: UUID, organization_id: str
) -> List[models.Metric]:
    """Get all metrics associated with a test set.

    Queries Metric via the association table rather than reading TestSet.metrics
    directly -- robust regardless of whether the caller's TestSet object eager-loaded it.
    """
    return (
        QueryBuilder(db, models.Metric)
        .with_related(include(models.Metric.metric_type), include(models.Metric.backend_type))
        .with_organization_filter(organization_id)
        .with_custom_filter(
            lambda q: q.join(models.test_set_metric_association).filter(
                models.test_set_metric_association.c.test_set_id == test_set_id
            )
        )
        .all()
    )


def get_test_set_requirement_metrics(db: Session, test_set_id: UUID) -> List[models.Metric]:
    """The metrics linked to the requirements of the test set's tests: what a run with
    requirement metrics judges. ``db`` must be scoped to the organization."""
    requirement_ids = (
        db.query(models.Test.requirement_id)
        .join(
            models.test_test_set_association,
            models.Test.id == models.test_test_set_association.c.test_id,
        )
        .filter(models.test_test_set_association.c.test_set_id == test_set_id)
        .filter(models.Test.requirement_id.isnot(None))
        .distinct()
    )
    return (
        db.query(models.Metric)
        .options(
            include(models.Metric.metric_type),
            include(models.Metric.backend_type),
        )
        .join(
            models.requirement_metric_association,
            models.Metric.id == models.requirement_metric_association.c.metric_id,
        )
        .filter(models.requirement_metric_association.c.requirement_id.in_(requirement_ids))
        .distinct()
        .all()
    )


def add_metric_to_test_set(
    db: Session, test_set_id: UUID, metric_id: UUID, user_id: UUID, organization_id: UUID
) -> bool:
    """Add a metric to a test set.

    Args:
        db: Database session
        test_set_id: ID of the test set
        metric_id: ID of the metric to add
        user_id: ID of the user performing the operation
        organization_id: ID of the organization

    Returns:
        bool: True if the metric was added, False if it was already associated
    """
    # Verify the test set exists AND belongs to the organization (SECURITY CRITICAL)
    test_set = (
        db.query(models.TestSet)
        .filter(models.TestSet.id == test_set_id, models.TestSet.organization_id == organization_id)
        .first()
    )
    if not test_set:
        raise ValueError(f"Test set with id {test_set_id} not found or not accessible")

    # Verify the metric exists AND belongs to the organization (SECURITY CRITICAL)
    metric = get_item(db, models.Metric, metric_id, organization_id)
    if not metric:
        raise ValueError(f"Metric with id {metric_id} not found or not accessible")

    # Check if the association already exists
    existing = (
        db.query(models.test_set_metric_association)
        .filter(
            models.test_set_metric_association.c.test_set_id == test_set_id,
            models.test_set_metric_association.c.metric_id == metric_id,
            models.test_set_metric_association.c.organization_id == organization_id,
        )
        .first()
    )

    if existing:
        return False

    # Create the association
    db.execute(
        models.test_set_metric_association.insert().values(
            test_set_id=test_set_id,
            metric_id=metric_id,
            user_id=user_id,
            organization_id=organization_id,
        )
    )

    # Transaction commit is handled by the session context manager
    return True


def remove_metric_from_test_set(
    db: Session, test_set_id: UUID, metric_id: UUID, organization_id: UUID
) -> bool:
    """Remove a metric from a test set.

    Args:
        db: Database session
        test_set_id: ID of the test set
        metric_id: ID of the metric to remove
        organization_id: ID of the organization

    Returns:
        bool: True if the metric was removed, False if it wasn't associated
    """
    # Verify the test set exists AND belongs to the organization (SECURITY CRITICAL)
    test_set = (
        db.query(models.TestSet)
        .filter(models.TestSet.id == test_set_id, models.TestSet.organization_id == organization_id)
        .first()
    )
    if not test_set:
        raise ValueError(f"Test set with id {test_set_id} not found or not accessible")

    # Verify the metric exists AND belongs to the organization (SECURITY CRITICAL)
    metric = get_item(db, models.Metric, metric_id, organization_id)
    if not metric:
        raise ValueError(f"Metric with id {metric_id} not found or not accessible")

    association = models.test_set_metric_association
    removed = db.execute(
        association.delete()
        .where(
            association.c.test_set_id == test_set_id,
            association.c.metric_id == metric_id,
            association.c.organization_id == organization_id,
        )
        .returning(association.c.metric_id)
    ).all()

    # Transaction commit is handled by the session context manager
    return bool(removed)
