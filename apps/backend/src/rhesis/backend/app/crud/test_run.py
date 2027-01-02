"""CRUD operations for test runs.

``get_test_run`` and ``get_test_runs`` both push ``_defer_endpoint_last_token`` through
``with_custom_filter``. The eager chain down to ``TestConfiguration.endpoint`` would
otherwise pull ``Endpoint.last_token`` -- a large encrypted OAuth token that no test run
response ever returns -- into every row.

``get_test_run_metrics`` extracts metric names with Postgres' ``jsonb_object_keys()``
rather than loading ``TestResult.test_metrics`` and deduplicating in Python, so the JSONB
payloads stay in the database.

``create_test_run`` generates a memorable name when the caller leaves it blank, and falls
back to a timestamp-based one if generation fails. ``delete_test_run`` is a soft delete;
the cascade to test results is driven by ``config/cascade_config.py`` inside
``delete_item``.
"""

import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import Integer, String, cast, column, func, literal_column, or_, select
from sqlalchemy import true as sa_true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Row
from sqlalchemy.orm import Query, Session, joinedload, selectinload

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import (
    AISpanAttributes,
    EntityType,
    MetricEntryKey,
    RunOrigin,
)
from rhesis.backend.app.crud.test_trials import planned_tests_expression
from rhesis.backend.app.crud.trace_usage import run_model_pairs, run_usage_totals
from rhesis.backend.app.outcomes import INCONCLUSIVE_RESULT, Verdict
from rhesis.backend.app.schemas.insights import InsightsRunScope
from rhesis.backend.app.schemas.test_set import TagMatch
from rhesis.backend.app.scope import bypass_tenant_filter
from rhesis.backend.app.services.telemetry.providers import resolve_provider
from rhesis.backend.app.utils.crud_utils import (
    bulk_delete_by_ids,
    bulk_update,
    count_items,
    create_item,
    delete_item,
    get_item_detail,
    get_items_detail,
    update_item,
)
from rhesis.backend.app.utils.name_generator import generate_memorable_name
from rhesis.backend.app.utils.query_utils import QueryBuilder, include

logger = logging.getLogger(__name__)


# Relationships loaded for TestRun detail responses. Matches schemas.TestRunDetail.
# assignee/owner/organization/experiment/project (TestRun's own top-level fields) are
# unused, excluded; the nested test_configuration.endpoint.project chain below is a
# separate, still-used field.
_TEST_RUN_RELATED_FIELDS = (
    include(models.TestRun.status),
    include(models.TestRun.user),
    include(models.TestRun.dev_work),
    include(models.TestRun.test_configuration, models.TestConfiguration.endpoint),
    include(
        models.TestRun.test_configuration,
        models.TestConfiguration.endpoint,
        models.Endpoint.project,
    ),
    include(models.TestRun.test_configuration, models.TestConfiguration.test_set),
    include(
        models.TestRun.test_configuration,
        models.TestConfiguration.test_set,
        models.TestSet.test_set_type,
    ),
    # EndpointReference and ProjectReference both serialize `tags`, and both sit too
    # deep for get_item_detail's derived-field cascade, which only walks one hop from
    # TestRun. Without these the two collections lazy-load during serialization -- two
    # extra queries on every run detail response, and the first backend call the test
    # run detail page makes.
    include(
        models.TestRun.test_configuration,
        models.TestConfiguration.endpoint,
        models.Endpoint._tags_relationship,
        models.TaggedItem.tag,
    ),
    include(
        models.TestRun.test_configuration,
        models.TestConfiguration.endpoint,
        models.Endpoint.project,
        models.Project._tags_relationship,
        models.TaggedItem.tag,
    ),
)


def run_ids_in_scope(
    db: Session, scope: InsightsRunScope, organization_id: str | None = None
) -> Query:
    """A query for the ids of the runs in scope, to use inside another query."""
    query = db.query(models.TestRun.id).filter(models.TestRun.deleted_at.is_(None))
    if organization_id is not None:
        query = query.filter(models.TestRun.organization_id == organization_id)
    if scope.created_after is not None:
        query = query.filter(models.TestRun.created_at >= scope.created_after)
    if not scope.include_experiments:
        query = query.filter(models.TestRun.experiment_id.is_(None))
    if not scope.include_dev_runs:
        query = query.filter(models.TestRun.origin != RunOrigin.LOCAL.value)
    if scope.tags:
        tagged = (
            db.query(models.TaggedItem.entity_id)
            .join(models.Tag, models.Tag.id == models.TaggedItem.tag_id)
            .filter(
                models.TaggedItem.entity_type == EntityType.TEST_RUN.value,
                func.lower(models.Tag.name).in_([tag.strip().lower() for tag in scope.tags]),
            )
        )
        query = query.filter(models.TestRun.id.in_(tagged))
    return query


def _defer_endpoint_last_token(q):
    """Defer Endpoint.last_token — a large encrypted OAuth token never returned in responses."""
    return q.options(
        joinedload(models.TestRun.test_configuration)
        .joinedload(models.TestConfiguration.endpoint)
        .defer(models.Endpoint.last_token)
    )


def get_test_run(
    db: Session,
    test_run_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.TestRun]:
    """Get test_run with relationships eagerly loaded (including nested chains)."""
    return get_item_detail(
        db,
        models.TestRun,
        test_run_id,
        organization_id,
        user_id,
        related_fields=_TEST_RUN_RELATED_FIELDS,
        extra_filter=_defer_endpoint_last_token,
    )


# Relationships get_verdict_matrix actually reads off the run: status.name, and (only on the
# legacy-run fallback path, for a run dispatched before the metric-plan snapshot shipped)
# test_configuration.test_set_id. Neither needs get_test_run's full detail load (endpoint, its
# project, test_set, test_set_type, plus every derived-field tag/comment/task selectin those
# pull in) -- this endpoint is polled every 3s while a run is live and refetched on every
# WebSocket progress event, so the extra weight repeats often.
_TEST_RUN_VERDICT_MATRIX_RELATED_FIELDS = (
    include(models.TestRun.status, cols=[models.Status.id, models.Status.name]),
    include(
        models.TestRun.test_configuration,
        cols=[models.TestConfiguration.id, models.TestConfiguration.test_set_id],
    ),
)


def get_test_run_for_verdict_matrix(
    db: Session,
    test_run_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.TestRun]:
    """Minimal ``TestRun`` load for the verdict-matrix endpoint -- see
    ``_TEST_RUN_VERDICT_MATRIX_RELATED_FIELDS`` for what it does and doesn't load.

    ``derived_fields=False`` because TestRun carries the comments/tasks/tags mixins:
    the default cascade would add 3 selectin queries this response never reads, and
    re-add the ``organization`` joinedload the list above deliberately excludes.
    """
    return get_item_detail(
        db,
        models.TestRun,
        test_run_id,
        organization_id=organization_id,
        user_id=user_id,
        related_fields=_TEST_RUN_VERDICT_MATRIX_RELATED_FIELDS,
        derived_fields=False,
    )


def has_sibling_test_runs(
    db: Session,
    test_set_id: uuid.UUID,
    exclude_run_id: uuid.UUID,
    organization_id: str | None = None,
) -> bool:
    """Whether any other non-deleted TestRun exists on ``test_set_id`` besides
    ``exclude_run_id`` -- gates the Compare FAB. A single indexed EXISTS query
    (``ix_test_configuration_test_set_id``, ``ix_test_run_test_configuration_id``)
    in place of a full paginated TestRun list plus its per-run stats aggregation.
    """
    query = (
        db.query(models.TestRun.id)
        .join(
            models.TestConfiguration,
            models.TestRun.test_configuration_id == models.TestConfiguration.id,
        )
        .filter(models.TestConfiguration.test_set_id == test_set_id)
        .filter(models.TestRun.id != exclude_run_id)
        .filter(models.TestRun.deleted_at.is_(None))
    )
    if organization_id:
        query = query.filter(models.TestRun.organization_id == uuid.UUID(str(organization_id)))
    return db.query(query.exists()).scalar()


def sum_run_test_counts(
    db: Session,
    organization_id: str,
    project_id: Optional[uuid.UUID],
    status_names: List[str],
    created_since: datetime,
) -> int:
    """Total of ``attributes.total_tests`` over one project's runs in *status_names*.

    ``project_id=None`` means the org's project-less runs. Project RLS still
    applies underneath the explicit filters: the session must be scoped to
    *project_id*, or the rows are invisible and this returns 0.
    """
    project_filter = (
        models.TestRun.project_id.is_(None)
        if project_id is None
        else models.TestRun.project_id == project_id
    )
    with bypass_tenant_filter():
        total = (
            db.query(func.sum(cast(models.TestRun.attributes["total_tests"].astext, Integer)))
            .join(models.Status, models.TestRun.status_id == models.Status.id)
            .filter(
                models.TestRun.organization_id == uuid.UUID(str(organization_id)),
                project_filter,
                models.Status.name.in_(status_names),
                models.TestRun.created_at >= created_since,
                models.TestRun.deleted_at.is_(None),
            )
            .scalar()
        )
    return total or 0


def trigger_filter(trigger: str | None):
    """Runs started by a schedule, or by a person. Runs from before schedules count as manual."""

    def _filter(q):
        if trigger is None:
            return q
        stored = models.TestRun.attributes["trigger"].astext
        if trigger == "schedule":
            return q.filter(stored == "schedule")
        return q.filter(or_(stored.is_(None), stored != "schedule"))

    return _filter


def endpoint_filter(endpoint_id: uuid.UUID | None):
    """Runs against one endpoint, which a run holds through its test configuration."""

    def _filter(q):
        if endpoint_id is None:
            return q
        return q.filter(
            models.TestRun.test_configuration.has(
                models.TestConfiguration.endpoint_id == endpoint_id
            )
        )

    return _filter


def _test_run_experiment_filter(
    db: Session,
    experiment_id: str | None,
    parameter_version: str | None,
    has_experiment: bool | None,
    has_annotations: bool | None,
    trigger: str | None = None,
):
    """Build the experiment/parameter/annotation row-selection filter for get_test_runs.

    A row-selection filter (like ``with_odata_filter``), not a loader option --
    must run on the phase-1 id query so the right page of ids is picked in the
    first place; see get_items_detail's ``extra_filter`` vs ``hydrate_filter``.
    """

    def _filter(q):
        if experiment_id:
            q = q.filter(models.TestRun.experiment_id == experiment_id)
        if parameter_version:
            q = q.filter(
                models.TestRun.attributes["parameter_version"].astext == str(parameter_version)
            )
        if has_experiment is True:
            q = q.filter(models.TestRun.experiment_id.isnot(None))
        elif has_experiment is False:
            q = q.filter(models.TestRun.experiment_id.is_(None))
        if has_annotations is not None:
            annotated_result_exists = (
                db.query(models.Annotation.id)
                .join(
                    models.TestResult,
                    (models.Annotation.entity_id == models.TestResult.id)
                    & (models.Annotation.entity_type == "TestResult"),
                )
                .filter(
                    models.TestResult.test_run_id == models.TestRun.id,
                    models.Annotation.deleted_at.is_(None),
                )
                .exists()
            )
            q = q.filter(annotated_result_exists if has_annotations else ~annotated_result_exists)
        return trigger_filter(trigger)(q)

    return _filter


def in_batch_filter(in_batch: bool | None):
    """Only runs started as part of a batch, or only runs started on their own."""

    def _filter(q):
        if in_batch is None:
            return q
        return q.filter(_batch_key().isnot(None) if in_batch else _batch_key().is_(None))

    return _filter


def _list_rows(selection, endpoint_id, in_batch, grouping):
    """The list's own filters, applied in order, with batch grouping last."""
    return lambda q: grouping(in_batch_filter(in_batch)(endpoint_filter(endpoint_id)(selection(q))))


def _narrows_list(*filters) -> bool:
    return any(f not in (None, "") for f in filters)


def _ranked_batch_runs(db: Session, organization_id: str | None, matched_ids=None):
    """Every live batch run in the org with its place in its batch, first run first.

    With ``matched_ids``, each also says whether any run of its batch matched. That check
    sits in the select list, where Postgres runs it as one hashed lookup; as
    ``batch_id IN (...)`` in a WHERE it became a join, which a low row estimate turns
    into a nested loop.
    """
    run = models.TestRun
    batch_runs = (
        db.query(
            run.id.label("id"),
            _batch_key().label("batch_id"),
            cast(_batch_key("batch_index"), Integer).label("batch_index"),
            run.created_at.label("created_at"),
            *([run.id.in_(matched_ids).label("matched")] if matched_ids is not None else []),
        )
        .filter(
            run.organization_id == organization_id,
            run.deleted_at.is_(None),
            _batch_key().isnot(None),
        )
        .subquery()
    )
    batch = batch_runs.c.batch_id
    columns = [
        batch_runs.c.id,
        func.row_number()
        .over(
            partition_by=batch,
            order_by=(batch_runs.c.batch_index, batch_runs.c.created_at, batch_runs.c.id),
        )
        .label("position"),
    ]
    if matched_ids is not None:
        columns.append(
            func.bool_or(batch_runs.c.matched).over(partition_by=batch).label("any_matched")
        )
    return select(*columns).subquery()


def batch_rows_filter(
    db: Session, organization_id: str | None, enabled: bool, filtered: bool = True
):
    """One row per batch: its first live run stands in for the batch.

    ``filtered`` says whether anything narrows the list. When it does, a batch is kept
    when any of its runs matches, so a search for one run's name finds its batch. When
    nothing does, every batch is kept, and the test is per row: a run outside a batch, or
    a batch's first run. That lets Postgres walk the created_at index and stop at the
    page, as it does for the plain list. Applied last, over the other filters.
    """

    def _filter(q):
        if not enabled:
            return q
        run = models.TestRun
        if not filtered:
            ranked = _ranked_batch_runs(db, organization_id)
            first_runs = select(ranked.c.id).where(ranked.c.position == 1)
            return q.filter(or_(_batch_key().is_(None), run.id.in_(first_runs)))

        matching = (
            q.filter(run.deleted_at.is_(None))
            .with_entities(run.id.label("id"), _batch_key().label("batch_id"))
            .order_by(None)
            # Read twice below; as a CTE the filters, search included, run once.
            .cte("matching")
        )
        ranked = _ranked_batch_runs(db, organization_id, matched_ids=select(matching.c.id))
        first_runs = select(ranked.c.id).where(ranked.c.position == 1, ranked.c.any_matched)
        singles = select(matching.c.id).where(matching.c.batch_id.is_(None))
        # A new query, not a narrowing of ``q``: a batch's first run may not match the
        # filters itself. ``q``'s filters still decide, through ``matching``.
        return db.query(run).filter(
            run.organization_id == organization_id,
            or_(run.id.in_(singles), run.id.in_(first_runs)),
        )

    return _filter


# Stored in each run's attributes rather than as a column.
TOTAL_TESTS_SORT_FIELD = "total_tests"


def get_test_runs(
    db: Session,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
    experiment_id: str | None = None,
    parameter_version: str | None = None,
    has_experiment: bool | None = None,
    has_annotations: bool | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    trigger: str | None = None,
    endpoint_id: uuid.UUID | None = None,
    group_batches: bool = False,
    in_batch: bool | None = None,
) -> List[models.TestRun]:
    from rhesis.backend.app.crud.test_run_batch_sort import BATCH_SORT_FIELDS, apply_batch_sort

    selection = _test_run_experiment_filter(
        db, experiment_id, parameter_version, has_experiment, has_annotations, trigger
    )
    grouping = batch_rows_filter(
        db,
        organization_id,
        group_batches,
        filtered=_narrows_list(
            filter,
            experiment_id,
            parameter_version,
            has_experiment,
            has_annotations,
            trigger,
            endpoint_id,
            in_batch,
        ),
    )

    rows = _list_rows(selection, endpoint_id, in_batch, grouping)
    extra_filter = rows
    if group_batches and sort_by in BATCH_SORT_FIELDS:
        # A batch row sorts by its batch's figure, which the generic sort can't see.
        batch_sort_by, sort_by = sort_by, None

        def extra_filter(q):
            return apply_batch_sort(rows(q), batch_sort_by, sort_order, organization_id)

    elif sort_by == TOTAL_TESTS_SORT_FIELD:
        # Kept in attributes, which the generic sort can't read.
        total = planned_tests_expression()
        order = total.desc() if sort_order.lower() == "desc" else total.asc()
        sort_by = None

        def extra_filter(q):
            return rows(q).order_by(order.nullslast(), models.TestRun.id)

    return get_items_detail(
        db,
        models.TestRun,
        skip,
        limit,
        sort_by,
        sort_order,
        filter,
        related_fields=_TEST_RUN_RELATED_FIELDS,
        organization_id=organization_id,
        user_id=user_id,
        extra_filter=extra_filter,
        hydrate_filter=_defer_endpoint_last_token,
    )


def count_test_runs(
    db: Session,
    filter: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    has_experiment: bool | None = None,
    has_annotations: bool | None = None,
    trigger: str | None = None,
    endpoint_id: uuid.UUID | None = None,
    group_batches: bool = False,
    in_batch: bool | None = None,
) -> int:
    """The list total with the filters ``with_count_header`` can't see."""
    selection = _test_run_experiment_filter(
        db, None, None, has_experiment, has_annotations, trigger
    )
    grouping = batch_rows_filter(
        db,
        organization_id,
        group_batches,
        filtered=_narrows_list(
            filter, None, None, has_experiment, has_annotations, trigger, endpoint_id, in_batch
        ),
    )
    return count_items(
        db,
        models.TestRun,
        filter,
        organization_id,
        user_id,
        extra_filter=_list_rows(selection, endpoint_id, in_batch, grouping),
    )


def get_test_run_requirements(
    db: Session, test_run_id: uuid.UUID, organization_id: str | None = None
) -> List[models.Requirement]:
    """Get requirements that have test results for a test run, filtered by organization."""
    # Verify the test run exists (UUID lookup is safe)
    test_run = get_test_run(db, test_run_id, organization_id=organization_id)
    if not test_run:
        raise ValueError(f"Test run with id {test_run_id} not found")

    # Get unique requirement IDs from tests that have results in this test run
    # SECURITY: Add organization filtering
    requirement_ids_query = (
        db.query(models.Test.requirement_id)
        .join(models.TestResult, models.Test.id == models.TestResult.test_id)
        .filter(
            models.TestResult.test_run_id == test_run_id,
            models.Test.requirement_id.isnot(None),  # Only tests that have a requirement
        )
    )

    # Apply organization filtering (SECURITY CRITICAL)
    if organization_id:
        from uuid import UUID

        requirement_ids_query = requirement_ids_query.filter(
            models.Test.organization_id == UUID(organization_id)
        )

    requirement_ids_query = requirement_ids_query.distinct()

    requirement_ids = [row[0] for row in requirement_ids_query.all()]

    if not requirement_ids:
        return []

    # Get the actual requirement objects with proper filtering
    return (
        QueryBuilder(db, models.Requirement)
        .with_related(include(models.Requirement.user))
        .with_visibility_filter()
        .with_custom_filter(lambda q: q.filter(models.Requirement.id.in_(requirement_ids)))
        .with_sorting("name", "asc")
        .all()
    )


def get_test_run_metrics(
    db: Session,
    test_run_id: uuid.UUID,
    organization_id: uuid.UUID | str | None = None,
) -> List[str]:
    """Get distinct metric names actually evaluated in a specific test run.

    Uses jsonb_object_keys() in Postgres to extract and deduplicate metric
    names at the database level, avoiding transferring full JSONB payloads
    to the application layer.
    """
    metric_key = func.jsonb_object_keys(models.TestResult.test_metrics["metrics"]).label(
        "metric_name"
    )

    query = db.query(metric_key).filter(
        models.TestResult.test_run_id == test_run_id,
        models.TestResult.test_metrics.isnot(None),
        func.jsonb_typeof(models.TestResult.test_metrics["metrics"]) == "object",
    )

    if organization_id:
        try:
            org_uuid = (
                organization_id
                if isinstance(organization_id, uuid.UUID)
                else uuid.UUID(str(organization_id))
            )
        except ValueError:
            return []
        query = query.filter(models.TestResult.organization_id == org_uuid)

    return sorted({name for (name,) in query.distinct().all()})


def create_test_run(
    db: Session,
    test_run: schemas.TestRunCreate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> models.TestRun:
    """Create a new test run with automatic name generation if no name is provided"""

    # If no name is provided or it's empty, generate a memorable one
    if not test_run.name or not test_run.name.strip():
        # Get organization_id for scoping uniqueness
        organization_id = test_run.organization_id
        if not organization_id:
            # Try to get from session context if not explicitly provided
            from rhesis.backend.app.utils.crud_utils import get_current_organization_id

            organization_id = get_current_organization_id(db)

        if organization_id:
            try:
                generated_name = generate_memorable_name(db, organization_id)
                logger.info(f"Generated memorable name for test run: {generated_name}")

                # Create a new TestRunCreate with the generated name
                test_run_dict = (
                    test_run.model_dump() if hasattr(test_run, "model_dump") else test_run.dict()
                )
                test_run_dict["name"] = generated_name
                test_run = schemas.TestRunCreate(**test_run_dict)
            except Exception as e:
                logger.warning(f"Failed to generate memorable name: {e}. Using fallback.")
                # Fallback to a simple timestamp-based name
                import time

                timestamp = int(time.time())
                test_run_dict = (
                    test_run.model_dump() if hasattr(test_run, "model_dump") else test_run.dict()
                )
                test_run_dict["name"] = f"test-run-{timestamp}"
                test_run = schemas.TestRunCreate(**test_run_dict)
        else:
            logger.warning("No organization_id available for test run name generation")

    return create_item(
        db, models.TestRun, test_run, organization_id=organization_id, user_id=user_id
    )


def update_test_run(
    db: Session,
    test_run_id: uuid.UUID,
    test_run: schemas.TestRunUpdate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.TestRun]:
    """Update test_run.

    Responses leave out ``attributes.metric_plan``, so an update that sends attributes back
    keeps the stored plan instead of erasing it.
    """
    attributes = test_run.attributes
    if attributes is not None and "metric_plan" not in attributes:
        existing = db.get(models.TestRun, test_run_id)
        plan = (existing.attributes or {}).get("metric_plan") if existing else None
        if plan is not None:
            test_run = test_run.model_copy(
                update={"attributes": {**attributes, "metric_plan": plan}}
            )
    return update_item(db, models.TestRun, test_run_id, test_run, organization_id, user_id)


def delete_test_run(
    db: Session, test_run_id: uuid.UUID, organization_id: str, user_id: str
) -> Optional[models.TestRun]:
    """
    Soft delete a test run.

    Automatically cascades to all associated test results based on configuration
    in config/cascade_config.py. Uses efficient bulk UPDATE for cascade operations.

    This operation is fully transactional - either all entities are soft deleted
    or none are (in case of error, changes are rolled back).

    Args:
        db: Database session
        test_run_id: ID of the test run to delete
        organization_id: Organization ID for tenant context
        user_id: User ID for tenant context

    Returns:
        The soft-deleted test run or None if not found

    Raises:
        Exception: If any error occurs during deletion (triggers rollback)
    """
    # delete_item() automatically handles cascade based on cascade_config.py
    return delete_item(
        db, models.TestRun, test_run_id, organization_id=organization_id, user_id=user_id
    )


def bulk_delete_test_runs(
    db: Session,
    test_run_ids: List[uuid.UUID],
    organization_id: str,
    user_id: str,
) -> Dict[str, List[str]]:
    """
    Soft delete multiple test runs in one transaction, enforcing the same
    owner-only rule as the single-item delete route: only the creator may
    delete their own test run. Ids that exist but belong to someone else are
    reported in "forbidden_ids" rather than silently skipped or deleted.
    """
    return bulk_delete_by_ids(
        db,
        models.TestRun,
        test_run_ids,
        organization_id=organization_id,
        user_id=user_id,
        owner_attr="user_id",
    )


def get_test_run_task_ids(
    db: Session,
    test_run_ids: List[uuid.UUID],
    organization_id: str,
    user_id: str,
) -> Dict[uuid.UUID, Tuple[Optional[str], Optional[str]]]:
    """Map ids in ``test_run_ids`` to (status_name, task_id).

    Used by the bulk-delete route to find active runs among the ones it's
    about to soft-delete, so their Celery task can be revoked -- same as the
    single-item delete route does per-run. Deciding which status counts as
    "active" is left to the caller (RunStatus lives in tasks/, which this
    module must not import -- see AGENTS.md's tasks-layout rule).

    Scoped to ``user_id``'s own runs, matching bulk_delete_test_runs's
    owner_attr check: the caller only ever consults this for ids that end up
    in "deleted_ids", so fetching runs that would land in "forbidden_ids"
    (visible in-org but not owned) would just be discarded work.
    """
    rows = (
        QueryBuilder(db, models.TestRun)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_related(include(models.TestRun.status))
        .with_custom_filter(lambda q: q.filter(models.TestRun.id.in_(test_run_ids)))
        .with_custom_filter(lambda q: q.filter(models.TestRun.user_id == user_id))
        .all()
    )
    return {
        row.id: (row.status.name if row.status else None, (row.attributes or {}).get("task_id"))
        for row in rows
    }


def get_run_configuration_attributes(
    db: Session, test_run_id: uuid.UUID
) -> Optional[Dict[str, Any]]:
    """The attributes of the configuration a run was started from."""
    row = (
        db.query(models.TestConfiguration.attributes)
        .join(models.TestRun, models.TestRun.test_configuration_id == models.TestConfiguration.id)
        .filter(models.TestRun.id == test_run_id)
        .first()
    )
    return row[0] if row else None


def get_ordered_tests_for_test_set(
    db: Session,
    test_set_id: uuid.UUID,
    organization_id: str | None = None,
    tests_tagged: Sequence[str] = (),
    test_ids: Optional[Sequence[str]] = None,
    match: TagMatch | None = None,
) -> List[Tuple[str, Optional[str], bool]]:
    """Return ``[(test_id, requirement_id, is_multi_turn)]`` for a test set, ordered by test id.

    With ``tests_tagged``, only the tests carrying any or all of them, per ``match``. With
    ``test_ids``, those versions of a file's tests, whether the set shows them or not.

    Lean projection query (no ORM model hydration) used to snapshot the metric
    plan's ``test_order`` at dispatch time, as the fallback column list for a
    legacy test run with no stored plan, and (via ``is_multi_turn``) to apply
    the same single-turn/multi-turn scope filtering the execution path uses.
    """
    from rhesis.backend.app.constants import TestType
    from rhesis.backend.app.models.test import Test, test_test_set_association
    from rhesis.backend.app.models.type_lookup import TypeLookup
    from rhesis.backend.app.utils.hidden_rows import is_runnable_test

    query = (
        db.query(Test.id, Test.requirement_id, TypeLookup.type_value)
        .outerjoin(TypeLookup, Test.test_type_id == TypeLookup.id)
        .filter(Test.deleted_at.is_(None), is_runnable_test())
    )
    if test_ids is None:
        query = query.join(
            test_test_set_association, test_test_set_association.c.test_id == Test.id
        ).filter(test_test_set_association.c.test_set_id == test_set_id)
    else:
        query = query.filter(Test.file_test_set_id == test_set_id, Test.id.in_(test_ids))
    if organization_id:
        query = query.filter(Test.organization_id == uuid.UUID(str(organization_id)))
    if tests_tagged:
        from rhesis.backend.app.crud.test_set import tagged_tests

        query = query.filter(tagged_tests(tests_tagged, match))

    rows = query.order_by(Test.id).all()
    return [
        (
            str(test_id),
            str(requirement_id) if requirement_id else None,
            type_value == TestType.MULTI_TURN.value,
        )
        for test_id, requirement_id, type_value in rows
    ]


def get_annotation_count_for_run(
    db: Session, test_run_id: uuid.UUID, organization_id: str | None = None
) -> int:
    """Count distinct tests with at least one annotation, for this run.

    A coarse presence count for the KPI row, not the test-vs-metric breakdown
    ``BreakdownsDrawer`` computes lazily from full test result bodies -- so it
    stays a single indexed-by-run aggregate instead of hydrating every result.
    """
    query = (
        db.query(func.count(func.distinct(models.TestResult.test_id)))
        .join(
            models.Annotation,
            (models.Annotation.entity_id == models.TestResult.id)
            & (models.Annotation.entity_type == "TestResult")
            & (models.Annotation.deleted_at.is_(None)),
        )
        .filter(models.TestResult.test_run_id == test_run_id)
    )
    if organization_id:
        query = query.filter(models.TestResult.organization_id == uuid.UUID(str(organization_id)))
    return query.scalar() or 0


def get_metric_verdicts_for_run(
    db: Session, test_run_id: uuid.UUID, organization_id: str | None = None
) -> List[Row]:
    """Return one row per (test, metric) evaluated in this run, from ``v_metric_stats``.

    Projects the columns the verdict grid reads rather than hydrating
    ``MetricStatsView`` instances: the verdict-matrix endpoint is refetched
    on every coalesced progress tick, per connected client, and a large run
    is tens of thousands of rows -- ORM hydration there is pure overhead for
    values that are read once and encoded into a string.
    """
    query = db.query(
        models.MetricStatsView.test_result_id,
        models.MetricStatsView.test_id,
        models.MetricStatsView.requirement_id,
        models.MetricStatsView.metric_name,
        models.MetricStatsView.effective_success,
        models.MetricStatsView.has_override,
        models.MetricStatsView.errored,
        models.MetricStatsView.created_at,
    ).filter(models.MetricStatsView.test_run_id == test_run_id)
    if organization_id:
        query = query.filter(
            models.MetricStatsView.organization_id == uuid.UUID(str(organization_id))
        )
    return query.all()


def get_unjudged_metrics_for_run(
    db: Session, test_run_id: uuid.UUID, organization_id: str | None = None
) -> Dict[Tuple[str, str], MetricEntryKey]:
    """Why each metric result in the run that reached no verdict has none, by
    ``(test_result_id, metric name)``: it was not applicable, or it errored. A score without
    a threshold is neither, and is left out."""
    metric = (
        func.jsonb_each(models.TestResult.test_metrics["metrics"])
        .table_valued(column("key", String), column("value", JSONB))
        .lateral("m")
    )
    not_applicable = metric.c.value["not_applicable"].astext == "true"
    # The JSON values Python reads as false are no error, as in classify_metrics.
    errored = metric.c.value[MetricEntryKey.ERROR.value].notin_([None, "", False, 0, [], {}])
    query = (
        db.query(models.TestResult.id, metric.c.key, not_applicable)
        .join(metric, sa_true())
        .filter(
            models.TestResult.test_run_id == test_run_id,
            models.TestResult.deleted_at.is_(None),
            # jsonb_each raises on a non-object, so skip rows without a metrics object.
            models.TestResult.test_metrics.isnot(None),
            func.jsonb_typeof(models.TestResult.test_metrics["metrics"]) == "object",
            or_(not_applicable, errored),
        )
    )
    if organization_id:
        query = query.filter(models.TestResult.organization_id == uuid.UUID(str(organization_id)))
    return {
        (str(result_id), key): MetricEntryKey.NOT_APPLICABLE if skipped else MetricEntryKey.ERROR
        for result_id, key, skipped in query.all()
    }


def test_has_planned_metrics(
    db: Session, test_run_id: uuid.UUID | str, test_id: uuid.UUID | str
) -> Optional[bool]:
    """Whether the run's dispatch-time ``metric_plan`` gives this test any metric.

    None when there is no plan to ask, or the test isn't one of its columns --
    callers must treat that as "unknown", not as "no metrics". Checked in
    SQL so the plan (one entry per test x metric) is never loaded.
    """
    test_id = str(test_id)
    attributes = models.TestRun.attributes
    plan = attributes["metric_plan"]
    row = (
        db.query(
            attributes.has_key("metric_plan"),
            plan["test_order"].contains([test_id]),
            plan["cell_keys"].has_key(test_id),
        )
        .filter(models.TestRun.id == uuid.UUID(str(test_run_id)))
        .first()
    )
    if row is None:
        return None
    has_plan, in_plan, has_metrics = row
    if not has_plan or not in_plan:
        return None
    return bool(has_metrics)


def get_test_outcomes_for_run(
    db: Session, test_run_id: uuid.UUID, organization_id: str | None = None
) -> Dict[str, str]:
    """Map ``test_id`` to its most recent result's outcome for this run.

    Reads ``v_test_result_stats.result`` directly: it now derives from
    ``test_result.execution``/``verdict`` (the outcome-model source of
    truth, see ``app/outcomes.py``) and distinguishes passed/failed/error/
    cancelled/pending on its own, so there is no synonym list left to run
    here.

    One refinement: the view folds an inconclusive verdict into "pending"
    (see ``GRID_RESULT``), which would make a finished test with no
    pass/fail verdict look like one that never ran. Those come back as
    "inconclusive" instead.
    """
    query = (
        db.query(
            models.TestResultStatsView.test_id,
            models.TestResultStatsView.result,
            models.TestResultStatsView.created_at,
            models.TestResult.verdict,
        )
        .join(
            models.TestResult,
            models.TestResult.id == models.TestResultStatsView.test_result_id,
        )
        .filter(models.TestResultStatsView.test_run_id == test_run_id)
    )
    if organization_id:
        query = query.filter(
            models.TestResultStatsView.organization_id == uuid.UUID(str(organization_id))
        )
    rows = query.all()

    latest: Dict[str, Tuple[Any, str]] = {}
    for test_id, result, created_at, verdict in rows:
        if verdict == Verdict.INCONCLUSIVE.value:
            result = INCONCLUSIVE_RESULT
        key = str(test_id)
        if key not in latest or created_at > latest[key][0]:
            latest[key] = (created_at, result)

    return {test_id: result for test_id, (_, result) in latest.items()}


# The per-run usage figures the test runs grid shows, and the keys it reads them by.
# Mirrors the column names on the traces list so the same number is called the same
# thing in both places.
USAGE_FIELDS = (
    "total_tokens",
    "total_input_tokens",
    "total_output_tokens",
    "total_cost_usd",
    "total_input_cost_usd",
    "total_output_cost_usd",
)


def empty_usage() -> Dict[str, Any]:
    """What a run with no traces reports.

    Zeros rather than nulls for the numbers, because the grid renders a dash for a run
    whose ``models`` is empty -- that is the field that distinguishes "nothing traced"
    from "traced nothing".
    """
    return {field: 0 for field in USAGE_FIELDS} | {"models": [], "providers": []}


def get_usage_statistics_for_runs(
    db: Session,
    test_run_ids,
    organization_id: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """Per-run token and cost totals, summed from the stored per-trace usage rows.

    Batched for the test runs grid, which needs these for a whole page. The rows are kept
    current from the spans (``crud/trace_usage.py``), so this reads a few rows per trace
    rather than every span of every trace.

    Returns:
        Dict keyed by ``str(test_run_id)``, each holding the six usage figures plus the
        distinct ``models`` and ``providers``. Runs with no traces get a zero-filled
        entry so the caller can index unconditionally.
    """
    run_id_strs = [str(rid) for rid in test_run_ids]
    stats: Dict[str, Dict[str, Any]] = {rid: empty_usage() for rid in run_id_strs}
    if not run_id_strs:
        return stats

    for row in run_usage_totals(db, run_id_strs, organization_id):
        bucket = stats.setdefault(str(row.run_id), empty_usage())
        bucket["total_tokens"] = int(row.total_tokens or 0)
        bucket["total_input_tokens"] = int(row.total_input_tokens or 0)
        bucket["total_output_tokens"] = int(row.total_output_tokens or 0)
        bucket["total_cost_usd"] = round(float(row.total_cost_usd or 0), 6)
        bucket["total_input_cost_usd"] = round(float(row.total_input_cost_usd or 0), 6)
        bucket["total_output_cost_usd"] = round(float(row.total_output_cost_usd or 0), 6)

    _attach_models_per_run(db, run_id_strs, organization_id, stats)
    return stats


def _attach_models_per_run(
    db: Session, run_ids, organization_id, stats: Dict[str, Dict[str, Any]]
) -> None:
    """Fill in each run's distinct models and providers.

    The provider is finished in Python because placing a model that reported none is a
    LiteLLM lookup.
    """
    # Kept as (model, provider) pairs rather than two sets. Deriving the lists separately
    # pairs the alphabetically first model with the alphabetically first provider, which
    # are routinely different rows; keying on the model alone drops a provider when one
    # model is served by two. See services/telemetry/token_totals.model_provider_pairs.
    pairs_by_run: Dict[str, set] = {}

    for run_id, model_name, reported in run_model_pairs(db, run_ids, organization_id):
        provider = resolve_provider({AISpanAttributes.MODEL_PROVIDER: reported}, model_name)
        pairs_by_run.setdefault(run_id, set()).add((model_name, provider))

    for run_id, pairs in pairs_by_run.items():
        ordered = sorted(pairs)
        bucket = stats.setdefault(run_id, empty_usage())
        bucket["models"] = list(dict.fromkeys(model for model, _ in ordered))
        bucket["providers"] = list(dict.fromkeys(provider for _, provider in ordered))


# --- test run groups --------------------------------------------------------------------------
# A group is the runs sharing ``attributes["batch_id"]``; nothing else stores it.


_BATCH_KEYS = frozenset({"batch_id", "batch_index"})


def _batch_key(key: str = "batch_id", run=models.TestRun):
    """``attributes->>'batch_id'`` (or another batch key) with the key written inline.

    A bound key is a parameter in a generic plan, which can't match the partial index on
    ``attributes->>'batch_id'`` (migration b7e4c1a9d320), so every batch read fell back to
    scanning the org's runs once psycopg had prepared it.
    """
    # Written into the SQL, so only known keys.
    if key not in _BATCH_KEYS:
        raise ValueError(f"Not a batch key: {key!r}")
    return run.attributes.op("->>", return_type=String)(literal_column(f"'{key}'"))


def list_batch_ids(
    db: Session,
    *,
    test_set_tag: str | None = None,
    schedule_id: uuid.UUID | None = None,
    test_set_ids: Sequence[uuid.UUID] | None = None,
    before: datetime | None = None,
    limit: int = 20,
    offset: int = 0,
) -> List[Tuple[str, datetime]]:
    """Batches as (batch id, when its first run was created), newest first.

    ``test_set_ids`` keeps the batches that ran every one of them, which is what
    makes two batches worth comparing: the comparison pairs runs by test set, so
    a batch missing one has nothing to put beside it.
    """
    started = func.min(models.TestRun.created_at)
    query = db.query(_batch_key().label("batch_id"), started.label("created_at")).filter(
        _batch_key().isnot(None), models.TestRun.deleted_at.is_(None)
    )
    if test_set_ids:
        wanted = list(dict.fromkeys(test_set_ids))
        query = query.join(
            models.TestConfiguration,
            models.TestRun.test_configuration_id == models.TestConfiguration.id,
        ).filter(models.TestConfiguration.test_set_id.in_(wanted))
    if test_set_tag is not None:
        query = query.filter(models.TestRun.attributes["batch_set_tag"].astext == test_set_tag)
    if schedule_id is not None:
        query = query.filter(models.TestRun.attributes["schedule_id"].astext == str(schedule_id))
    # By the output name, so the GROUP BY can never drift from the selected expression.
    query = query.group_by(literal_column("batch_id"))
    if before is not None:
        query = query.having(started < before)
    if test_set_ids:
        # Every one of them, not any: a batch that ran two of the three would
        # compare as though the third had simply not been judged yet.
        query = query.having(
            func.count(func.distinct(models.TestConfiguration.test_set_id))
            == len(dict.fromkeys(test_set_ids))
        )
    rows = query.order_by(started.desc()).offset(offset).limit(limit).all()
    return [(row.batch_id, row.created_at) for row in rows]


def latest_batch_per_schedule(
    db: Session, schedule_ids: Sequence[uuid.UUID]
) -> Dict[str, Tuple[str, datetime]]:
    """Each schedule's newest group, as ``{schedule id: (batch id, when it started)}``.

    One query for the whole page. A group's start is the first of its runs, so the groups
    are built first and the newest per schedule picked with ``DISTINCT ON``.
    """
    if not schedule_ids:
        return {}
    schedule_key = models.TestRun.attributes["schedule_id"].astext
    started = func.min(models.TestRun.created_at)
    # By the output names: the schedule key is still bound, and two bound keys never match.
    groups = (
        db.query(
            schedule_key.label("schedule_id"),
            _batch_key().label("batch_id"),
            started.label("created_at"),
        )
        .filter(
            schedule_key.in_([str(schedule_id) for schedule_id in schedule_ids]),
            _batch_key().isnot(None),
            models.TestRun.deleted_at.is_(None),
        )
        .group_by(literal_column("schedule_id"), literal_column("batch_id"))
        .subquery()
    )
    rows = (
        db.query(groups.c.schedule_id, groups.c.batch_id, groups.c.created_at)
        .distinct(groups.c.schedule_id)
        .order_by(groups.c.schedule_id, groups.c.created_at.desc())
        .all()
    )
    return {row.schedule_id: (row.batch_id, row.created_at) for row in rows}


def set_batch_name(db: Session, batch_id: str, name: str) -> List[uuid.UUID]:
    """Write ``name`` into every run of the batch; the ids of the runs it changed."""
    return bulk_update(
        db,
        models.TestRun,
        [_batch_key() == batch_id, models.TestRun.deleted_at.is_(None)],
        {
            models.TestRun.attributes: models.TestRun.attributes.op("||")(
                func.jsonb_build_object("batch_name", name)
            )
        },
        synchronize_session=False,
    )


def get_batch_runs(db: Session, batch_ids: Sequence[str]) -> List[models.TestRun]:
    """Every run of the given groups, with what a group's page shows, in group order."""
    if not batch_ids:
        return []
    return (
        db.query(models.TestRun)
        .options(
            joinedload(models.TestRun.status),
            joinedload(models.TestRun.test_configuration)
            .joinedload(models.TestConfiguration.test_set)
            .load_only(models.TestSet.id, models.TestSet.name, models.TestSet.test_set_type_id)
            .joinedload(models.TestSet.test_set_type)
            .load_only(models.TypeLookup.id, models.TypeLookup.type_value),
            joinedload(models.TestRun.test_configuration)
            .joinedload(models.TestConfiguration.endpoint)
            .load_only(models.Endpoint.id, models.Endpoint.name),
            selectinload(models.TestRun._tags_relationship).joinedload(models.TaggedItem.tag),
        )
        .filter(_batch_key().in_(list(batch_ids)), models.TestRun.deleted_at.is_(None))
        .order_by(
            cast(models.TestRun.attributes["batch_index"].astext, Integer),
            models.TestRun.created_at,
        )
        .all()
    )
