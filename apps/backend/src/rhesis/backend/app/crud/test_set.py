"""CRUD operations for test sets."""

import logging
import uuid
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import and_, delete, func, insert, select
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.schemas.explorer_metadata import TOPIC_MARKER_LABEL
from rhesis.backend.app.utils.crud_utils import (
    bulk_delete_by_ids,
    create_item,
    delete_item,
    get_item_detail,
    update_item,
)
from rhesis.backend.app.utils.hidden_rows import exclude_metric_owned

if TYPE_CHECKING:
    from rhesis.backend.app.schemas.test_set import TagMatch
from rhesis.backend.app.utils.query_utils import QueryBuilder, include

logger = logging.getLogger(__name__)


def get_test_set(
    db: Session,
    test_set_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.TestSet]:
    """
    Get a test set by its UUID, applying proper visibility filtering and organization scoping.

    Raises ``ItemDeletedException`` for a soft-deleted test set.
    """
    return get_item_detail(
        db, models.TestSet, test_set_id, organization_id=organization_id, user_id=user_id
    )


# Relationships serialized by TestSetDetailSchema. All many-to-one -- excludes
# collection relationships (prompts, tests, metrics, test runs)
# because those produce cartesian-product joins or lazy fan-out and none of
# these endpoints serialize them. comments/tasks/files/tags ARE serialized
# (via CountsMixin.counts / TagsMixin.tags) -- see with_default_derived_field_loads.
# license_type/owner/assignee/organization/project: unused, excluded.
_TEST_SET_RELATED_FIELDS = (
    include(models.TestSet.status),
    include(models.TestSet.user),
)


def simulating_test_set_ids(db: Session, test_set_ids: Sequence[uuid.UUID]) -> Set[uuid.UUID]:
    """The sets among ``test_set_ids`` holding at least one test with a simulation."""
    association = models.test.test_test_set_association
    rows = db.execute(
        select(association.c.test_set_id)
        .join(models.Test, models.Test.id == association.c.test_id)
        .where(
            association.c.test_set_id.in_(test_set_ids),
            models.Test.simulate.is_(True),
            models.Test.deleted_at.is_(None),
        )
        .distinct()
    )
    return {row[0] for row in rows}


def history_counts(db: Session, test_set_ids: Sequence[uuid.UUID]) -> Dict[uuid.UUID, int]:
    """How many tests in each of ``test_set_ids`` have written history (an assistant message);
    sets with none are left out."""
    association = models.test.test_test_set_association
    rows = db.execute(
        select(association.c.test_set_id, func.count(models.Test.id))
        .join(models.Test, models.Test.id == association.c.test_id)
        .where(
            association.c.test_set_id.in_(test_set_ids),
            models.Test.has_history,
            models.Test.deleted_at.is_(None),
        )
        .group_by(association.c.test_set_id)
    )
    return {test_set_id: count for test_set_id, count in rows}


def get_test_sets(
    db: Session,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
    has_runs: bool | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> List[models.TestSet]:
    """
    Get test sets with detail loading and proper filtering.
    Public test sets are visible regardless of organization.
    Organization filtering is applied when organization_id is provided.
    """
    query_builder = (
        QueryBuilder(db, models.TestSet)
        .with_related(*_TEST_SET_RELATED_FIELDS)
        .with_default_derived_field_loads()
        .with_organization_filter(organization_id)  # Apply organization filtering
        .with_visibility_filter(user_id)
        .with_odata_filter(filter)
        .with_pagination(skip, limit)
        .with_sorting(sort_by, sort_order)
    )

    # Add test runs filter if specified
    if has_runs is not None:

        def has_runs_filter(query):
            logger.info(f"Applying has_runs filter: {has_runs}")

            # Filter by an id subquery, not a direct join + .distinct() on `query` --
            # that query eager-loads Organization.sso_config (plain `json`), which
            # Postgres can't compare for DISTINCT.
            subquery_builder = QueryBuilder(db, models.TestSet).with_organization_filter(
                organization_id
            )
            subquery = (
                subquery_builder.build()
                .join(models.TestRun, models.TestRun.test_set_id == models.TestSet.id)
                .distinct()
                .with_entities(models.TestSet.id)
                .subquery()
            )
            if has_runs:
                filtered_query = query.filter(models.TestSet.id.in_(subquery))
                logger.info("Applied filter for test sets WITH runs")
            else:
                filtered_query = query.filter(~models.TestSet.id.in_(subquery))
                logger.info("Applied filter for test sets WITHOUT runs")
            return filtered_query

        query_builder = query_builder.with_custom_filter(has_runs_filter)

    # Exclude explorer test sets (they use the dedicated /explorer API)
    # A metric's tuning test set is reachable only through its metric.
    return (
        query_builder.with_custom_filter(lambda q: q.filter(models.TestSet.explorer_row.is_(False)))
        .with_custom_filter(exclude_metric_owned(models.TestSet))
        .all()
    )


def create_test_set(
    db: Session,
    test_set: schemas.TestSetCreate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> models.TestSet:
    """Create test_set."""
    return create_item(db, models.TestSet, test_set, organization_id, user_id)


def update_test_set(
    db: Session,
    test_set_id: uuid.UUID,
    test_set: schemas.TestSetUpdate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.TestSet]:
    """Update test_set."""
    return update_item(db, models.TestSet, test_set_id, test_set, organization_id, user_id)


def delete_test_set(
    db: Session, test_set_id: uuid.UUID, organization_id: str, user_id: str
) -> Optional[models.TestSet]:
    return delete_item(
        db, models.TestSet, test_set_id, organization_id=organization_id, user_id=user_id
    )


def get_test_set_by_nano_id_or_slug(
    db: Session, identifier: str, organization_id: str | None = None, user_id: str | None = None
) -> Optional[models.TestSet]:
    """
    Get a test set by its nano_id or slug, applying proper visibility filtering.

    Raises ``ItemDeletedException`` for a soft-deleted test set.
    """
    from rhesis.backend.app.utils.crud_utils import _check_and_raise_if_deleted

    item = (
        QueryBuilder(db, models.TestSet)
        .with_deleted()
        .with_related(*_TEST_SET_RELATED_FIELDS)
        .with_default_derived_field_loads()
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_custom_filter(
            lambda q: q.filter(
                (models.TestSet.nano_id == identifier) | (models.TestSet.slug == identifier)
            )
        )
        .first()
    )
    return _check_and_raise_if_deleted(item, models.TestSet, identifier, False)


def resolve_test_set(
    identifier: str, db: Session, organization_id: str | None = None
) -> Optional[models.TestSet]:
    """
    Resolve a test set from any valid identifier (UUID, nano_id, or slug).
    Returns None if not found or if there's an error parsing the identifier.

    Raises:
        ItemDeletedException: If the identifier resolves to a soft-deleted
            test set. Not caught here so callers get the same 410 behavior as
            a direct ID lookup.
    """
    try:
        # First try UUID
        try:
            identifier_uuid = uuid.UUID(identifier)
            db_test_set = get_test_set(
                db, test_set_id=identifier_uuid, organization_id=organization_id
            )
        except ValueError:
            # If not UUID, try nano_id or slug
            db_test_set = get_test_set_by_nano_id_or_slug(
                db, identifier, organization_id=organization_id
            )

        return db_test_set
    except ValueError:
        return None


def get_test_sets_for_test(
    db: Session,
    test_id: uuid.UUID,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    organization_id: str | None = None,
    user_id: str | None = None,
    filter: str | None = None,
) -> tuple[List[models.TestSet], int]:
    """
    Get test sets that contain a given test with pagination, sorting and filtering.

    Args:
        db: Database session
        test_id: ID of the test to find test sets for
        skip: Number of items to skip
        limit: Maximum number of items to return
        sort_by: Field to sort by
        sort_order: Sort order (asc/desc)
        organization_id: Organization ID for tenant scoping
        user_id: User ID for tenant scoping
        filter: OData filter string

    Returns:
        Tuple containing:
        - List of test sets with their related objects loaded
        - Total count before pagination
    """
    query_builder = (
        QueryBuilder(db, models.TestSet)
        .with_related(*_TEST_SET_RELATED_FIELDS)
        .with_default_derived_field_loads()
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_custom_filter(
            lambda q: q.join(models.test.test_test_set_association).filter(
                and_(
                    models.test.test_test_set_association.c.test_id == test_id,
                    models.test.test_test_set_association.c.organization_id == organization_id,
                )
            )
        )
        .with_odata_filter(filter)
    )

    total_count = query_builder.count()
    items = query_builder.with_pagination(skip, limit).with_sorting(sort_by, sort_order).all()

    return items, total_count


def get_test_sets_tagged(db: Session, tag_name: str) -> List[models.TestSet]:
    """The test sets carrying ``tag_name`` and not deleted, by name."""
    from rhesis.backend.app.crud.tag import tagged_entity_ids
    from rhesis.backend.app.schemas.tag import EntityType

    return (
        db.query(models.TestSet)
        .filter(
            models.TestSet.id.in_(tagged_entity_ids(EntityType.TEST_SET, [tag_name])),
            models.TestSet.deleted_at.is_(None),
        )
        .order_by(models.TestSet.name, models.TestSet.id)
        .all()
    )


def get_test_set_name(db: Session, test_set_id: uuid.UUID) -> Optional[str]:
    """The set's name in the session's scope, or ``None``."""
    row = db.query(models.TestSet.name).filter(models.TestSet.id == test_set_id).first()
    return row[0] if row else None


def _active_set_tests(db: Session, test_set_id: uuid.UUID, columns):
    """A query over the set's tests that aren't deleted, selecting ``columns``.

    Joins the test table explicitly so stale association rows don't count deleted tests.
    """
    from rhesis.backend.app.models.test import test_test_set_association

    return (
        db.query(*columns)
        .select_from(test_test_set_association)
        .join(models.Test, models.Test.id == test_test_set_association.c.test_id)
        .filter(
            test_test_set_association.c.test_set_id == test_set_id,
            models.Test.deleted_at.is_(None),
        )
    )


def _tagged(tag_names: Sequence[str], match: "TagMatch | None" = None):
    from rhesis.backend.app.crud.tag import entities_with_every_tag, tagged_entity_ids
    from rhesis.backend.app.schemas.tag import EntityType
    from rhesis.backend.app.schemas.test_set import TagMatch

    if match == TagMatch.ALL:
        return models.Test.id.in_(entities_with_every_tag(EntityType.TEST, tag_names))
    return models.Test.id.in_(tagged_entity_ids(EntityType.TEST, tag_names))


def count_set_tests(
    db: Session,
    test_set_id: uuid.UUID,
    tests_tagged: Sequence[str] = (),
    *,
    match: "TagMatch | None" = None,
    only_test_ids: Optional[Set[uuid.UUID]] = None,
    runnable: bool = False,
) -> int:
    """Active tests in the set, only those carrying ``tests_tagged`` when given.

    ``match`` decides whether a test needs any of the tags or all of them.
    With ``only_test_ids``, only those tests. With ``runnable``, not the explorer's topic markers
    nor tests with nothing to send.
    """
    query = _active_set_tests(db, test_set_id, [func.count(models.Test.id)])
    if runnable:
        label = models.Test.test_metadata["label"].astext
        query = query.filter(
            func.coalesce(label, "") != TOPIC_MARKER_LABEL, ~models.Test.has_nothing_to_send
        )
    if tests_tagged:
        query = query.filter(_tagged(tests_tagged, match))
    if only_test_ids is not None:
        query = query.filter(models.Test.id.in_(only_test_ids))
    return query.scalar() or 0


def set_test_ids_among(
    db: Session, test_set_id: uuid.UUID, test_ids: Set[uuid.UUID]
) -> Set[uuid.UUID]:
    """Which of ``test_ids`` are active tests of the set."""
    query = _active_set_tests(db, test_set_id, [models.Test.id]).filter(
        models.Test.id.in_(test_ids)
    )
    return {row.id for row in query.all()}


def tagged_set_test_ids(
    db: Session,
    test_set_id: uuid.UUID,
    tests_tagged: Sequence[str],
    *,
    match: "TagMatch | None" = None,
) -> Set[uuid.UUID]:
    """Ids of the set's active tests carrying ``tests_tagged``, any or all per ``match``."""
    query = _active_set_tests(db, test_set_id, [models.Test.id]).filter(
        _tagged(tests_tagged, match)
    )
    return {row[0] for row in query}


def get_test_set_test_tags(db: Session, test_set_id: uuid.UUID) -> List[tuple[str, int]]:
    """``[(tag name, test count)]`` over the set's active tests, by name."""
    from rhesis.backend.app.models.test import test_test_set_association
    from rhesis.backend.app.schemas.tag import EntityType

    rows = (
        db.query(models.Tag.name, func.count(func.distinct(models.Test.id)))
        .select_from(test_test_set_association)
        .join(models.Test, models.Test.id == test_test_set_association.c.test_id)
        .join(
            models.TaggedItem,
            and_(
                models.TaggedItem.entity_id == models.Test.id,
                models.TaggedItem.entity_type == EntityType.TEST.value,
            ),
        )
        .join(models.Tag, models.Tag.id == models.TaggedItem.tag_id)
        .filter(
            test_test_set_association.c.test_set_id == test_set_id,
            models.Test.deleted_at.is_(None),
        )
        .group_by(models.Tag.name)
        .order_by(models.Tag.name)
        .all()
    )
    return [(name, count) for name, count in rows]


def get_test_set_tests(
    db: Session,
    test_set_id: uuid.UUID,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
) -> tuple[List[models.Test], int]:
    """
    Get tests associated with a test set with pagination, sorting and filtering support.

    Args:
        db: Database session
        test_set_id: ID of the test set to get tests for
        skip: Number of items to skip
        limit: Maximum number of items to return
        sort_by: Field to sort by
        sort_order: Sort order (asc/desc)
        filter: OData filter string

    Returns:
        Tuple containing:
        - List of tests with their related objects loaded
        - Total count of tests before pagination
    """
    query_builder = (
        QueryBuilder(db, models.Test)
        # Eager-load the relationships TestDetailSchema serializes. with_related
        # picks the strategy per name from its own cardinality, so this can never
        # regress into the 22-join cartesian product that previously materialized
        # multi-GB intermediate result sets on this endpoint -- accidentally adding
        # a one-to-many name here (e.g. test_results/trace) would
        # route through selectin, not joinedload.
        .with_related(
            include(models.Test.user),
            include(models.Test.assignee),
            include(models.Test.owner),
            include(models.Test.topic),
            include(models.Test.requirement),
            include(models.Test.attached_metrics, models.Metric.backend_type),
        )
        .with_default_derived_field_loads()
        .with_visibility_filter()
        .with_custom_filter(
            lambda q: q.join(models.test.test_test_set_association).filter(
                models.test.test_test_set_association.c.test_set_id == test_set_id
            )
        )
        .with_odata_filter(filter)
    )

    # Get total count before pagination
    total_count = query_builder.count()

    # Get paginated results
    items = query_builder.with_pagination(skip, limit).with_sorting(sort_by, sort_order).all()

    return items, total_count


def bulk_delete_test_sets(
    db: Session,
    test_set_ids: List[uuid.UUID],
    organization_id: str,
    user_id: str,
) -> Dict[str, List[str]]:
    """
    Soft delete multiple test sets in one transaction.

    TestSet's ``visibility`` column is the only ownership gate on delete --
    unlike TestRun, there's no owner-only ":own" rule layered on top -- so
    this is a direct wrapper around the generic bulk helper.
    """
    return bulk_delete_by_ids(
        db,
        models.TestSet,
        test_set_ids,
        organization_id=organization_id,
        user_id=user_id,
    )


def add_tests_to_test_set(
    db: Session,
    test_set_id: uuid.UUID,
    test_ids: List[uuid.UUID],
    organization_id: str | uuid.UUID,
    user_id: str | uuid.UUID,
) -> List[uuid.UUID]:
    """Link tests to a test set and return the linked test ids.

    The caller filters out tests that are already linked; a duplicate violates
    the association's primary key.
    """
    if not test_ids:
        return []
    association = models.test_test_set_association
    rows = [
        {
            "test_id": test_id,
            "test_set_id": test_set_id,
            "organization_id": organization_id,
            "user_id": user_id,
        }
        for test_id in test_ids
    ]
    return list(db.scalars(insert(association).returning(association.c.test_id), rows))


def get_test_contents(
    db: Session, test_set_id: uuid.UUID
) -> List[Tuple[uuid.UUID, Optional[Dict[str, Any]], Optional[str], Optional[str]]]:
    """``(test id, metadata, origin, first message)`` for each test in the set,
    without ORM objects."""
    association = models.test_test_set_association
    rows = db.execute(
        select(
            models.Test.id,
            models.Test.test_metadata,
            models.Test.origin,
            models.Test.messages[0]["content"].astext,
        )
        .join(association, association.c.test_id == models.Test.id)
        .where(association.c.test_set_id == test_set_id, models.Test.deleted_at.is_(None))
    )
    return [tuple(row) for row in rows]


def remove_tests_from_test_set(
    db: Session,
    test_set_id: uuid.UUID,
    test_ids: List[uuid.UUID],
    organization_id: str | uuid.UUID | None = None,
) -> List[uuid.UUID]:
    """Unlink tests from a test set and return the unlinked test ids."""
    association = models.test_test_set_association
    criteria = [association.c.test_set_id == test_set_id, association.c.test_id.in_(test_ids)]
    if organization_id is not None:
        criteria.append(association.c.organization_id == organization_id)
    return list(db.scalars(delete(association).where(*criteria).returning(association.c.test_id)))
