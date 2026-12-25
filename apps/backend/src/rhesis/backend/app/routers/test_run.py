from datetime import datetime
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import Body, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.quota_gates import require_job_capacity, require_quota
from rhesis.backend.app.auth.rbac import require_object
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.constants import DevRunError
from rhesis.backend.app.crud import test_run as test_run_crud
from rhesis.backend.app.crud.telemetry import query_traces
from rhesis.backend.app.dependencies import (
    get_tenant_context,
    get_tenant_db_session,
    per_user_rate_limit,
)
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.dev_run import CompareRunsRequest
from rhesis.backend.app.schemas.telemetry import TraceListResponse, TraceSource
from rhesis.backend.app.schemas.test_run import (
    BatchRunAgainOut,
    RescoreOut,
    RunAgainOut,
    RunAgainRequest,
)
from rhesis.backend.app.schemas.test_run_batch import (
    TestRunBatchCreate,
    TestRunBatchDetail,
    TestRunBatchOut,
    TestRunBatchRename,
    TestRunBatchSummary,
)
from rhesis.backend.app.services import test_run as services_test_run
from rhesis.backend.app.services.dev_run.compare import compare as compare_runs
from rhesis.backend.app.services.dev_run.compare import read_comparison
from rhesis.backend.app.services.dev_run.failures import PAGE_SIZE as FAILURE_PAGE_SIZE
from rhesis.backend.app.services.dev_run.failures import run_failure_groups
from rhesis.backend.app.services.dev_run.summary import run_summary
from rhesis.backend.app.services.dev_work.errors import DevWorkProblem
from rhesis.backend.app.services.rescore import rescore_sources
from rhesis.backend.app.services.run_metrics import run_metric_entries
from rhesis.backend.app.services.telemetry.trace_summary import trace_summaries
from rhesis.backend.app.services.test_run import (
    get_test_results_for_test_run,
    test_run_results_to_csv,
)
from rhesis.backend.app.utils.content_disposition import attachment_disposition
from rhesis.backend.app.utils.database_exceptions import handle_database_exceptions
from rhesis.backend.app.utils.decorators import with_count_header
from rhesis.backend.app.utils.execution_validation import handle_execution_error
from rhesis.backend.app.utils.rate_limit import EXECUTION_RATE_LIMIT
from rhesis.backend.app.utils.select_projection import selected_fields
from rhesis.backend.jobs.enums import RunStatus

router = RhesisRouter(
    prefix="/test_runs",
    tags=["test_runs"],
    responses={404: {"description": "Not found"}},
    resource="test_run",
)


@router.post("/", response_model=schemas.TestRun)
@handle_database_exceptions(
    entity_name="test run", custom_unique_message="Test run with this configuration already exists"
)
def create_test_run(
    test_run: schemas.TestRunCreate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Create a new test run."""
    organization_id, user_id = tenant_context
    # Set the user_id to the current user if not provided
    if not test_run.user_id:
        test_run.user_id = current_user.id

    # Set the organization_id if not provided
    if not test_run.organization_id:
        test_run.organization_id = current_user.organization_id

    return test_run_crud.create_test_run(
        db=db, test_run=test_run, organization_id=organization_id, user_id=user_id
    )


@router.post(
    "/batches",
    response_model=TestRunBatchOut,
    **capability(Permission.TestSet.EXECUTE),
    dependencies=[per_user_rate_limit(EXECUTION_RATE_LIMIT)],
)
def start_test_run_batch(
    request: TestRunBatchCreate,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_EXECUTIONS)),
    _job_capacity: None = Depends(require_job_capacity),
):
    """Run several test sets, or every set carrying a tag, against one endpoint.

    One run per test set and experiment version, sharing a ``batch_id``. Every set is
    checked, and the quota for the whole batch, before any run starts.
    """
    from rhesis.backend.app.services.test_run_batch import start_batch

    try:
        return start_batch(db, current_user, request)
    except HTTPException:
        raise
    except Exception as e:
        raise handle_execution_error(e, operation="start test runs")


@router.get("/batches", response_model=list[TestRunBatchSummary])
def read_test_run_batches(
    test_set_tag: str | None = Query(None, description="Only batches started for this set tag."),
    schedule_id: UUID | None = Query(None, description="Only batches this schedule started."),
    test_set_ids: list[UUID] | None = Query(
        None, description="Only batches that ran every one of these test sets."
    ),
    before: datetime | None = Query(None, description="Only batches started before this time."),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Batches of test runs, newest first, each with its results so far."""
    from rhesis.backend.app.services.test_run_batch import list_batches

    organization_id, _ = tenant_context
    return list_batches(
        db,
        organization_id,
        test_set_tag=test_set_tag,
        schedule_id=schedule_id,
        test_set_ids=test_set_ids,
        before=before,
        limit=limit,
        offset=skip,
    )


@router.get("/batches/{batch_id}", response_model=TestRunBatchDetail)
def read_test_run_batch(
    batch_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """A batch of test runs: each run with its results so far, and the batch's totals."""
    from rhesis.backend.app.services.test_run_batch import get_batch

    organization_id, _ = tenant_context
    batch = get_batch(db, str(batch_id), organization_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Test run batch not found")
    return batch


@router.patch(
    "/batches/{batch_id}",
    response_model=TestRunBatchDetail,
    **capability(Permission.TestRun.UPDATE),
)
def rename_test_run_batch(
    batch_id: UUID,
    body: TestRunBatchRename,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Rename a batch of test runs."""
    from rhesis.backend.app.services.test_run_batch import rename_batch

    organization_id, _ = tenant_context
    batch = rename_batch(db, str(batch_id), body.name, organization_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Test run batch not found")
    return batch


@router.get("/", response_model=list[schemas.TestRunDetail])
@with_count_header(model=models.TestRun)
def read_test_runs(
    response: Response,
    skip: int = 0,
    limit: int = 100,
    sort_by: str = Query(
        "created_at",
        description=(
            "Field to sort by. Any TestRun column, the comments_count/tasks_count/"
            "tags_count/annotated_tests_count activity counts, endpoint.name, "
            "test_set.name, status, user.name, total_tests, or one of "
            "the usage totals aggregated from the run's traces: total_tokens, "
            "total_input_tokens, total_output_tokens, total_cost_usd, "
            "total_input_cost_usd, total_output_cost_usd, model. With group_batches, "
            "batch rows sort by their batch's figure."
        ),
    ),
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    select: str | None = Query(
        None,
        alias="$select",
        description="Comma-separated list of fields to return",
    ),
    has_experiment: bool | None = Query(
        None,
        description="Filter by experiment association: true = only runs with an experiment, "
        "false = only runs without, omit = all runs",
    ),
    has_annotations: bool | None = Query(
        None,
        description="Filter by human annotation activity on child test results: "
        "true = runs with at least one annotated test, "
        "false = runs with no annotated tests, omit = all runs",
    ),
    trigger: Literal["manual", "schedule"] | None = Query(
        None, description="Only runs a schedule started, or only runs a person started"
    ),
    endpoint_id: UUID | None = Query(None, description="Only runs against this endpoint"),
    in_batch: bool | None = Query(
        None,
        description="true = only runs started as part of a batch, false = only runs started "
        "on their own, omit = all runs",
    ),
    group_batches: bool = Query(
        False,
        description="One row per batch of runs, standing in for all of them and carrying a "
        "`batch` summary, with `stats` and `usage` summed over the batch. A batch is listed "
        "when any of its runs matches the filters; sorting uses its first run.",
    ),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get all test runs with their related objects"""
    results = test_run_crud.get_test_runs(
        db,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        has_experiment=has_experiment,
        has_annotations=has_annotations,
        organization_id=str(current_user.organization_id),
        user_id=str(current_user.id),
        trigger=trigger,
        endpoint_id=endpoint_id,
        group_batches=group_batches,
        in_batch=in_batch,
    )
    if group_batches or any(
        f is not None for f in (has_experiment, has_annotations, trigger, endpoint_id, in_batch)
    ):
        # with_count_header can't see these filters, so the total is counted again with them.
        organization_id, user_id = tenant_context
        response.headers["X-Total-Count"] = str(
            test_run_crud.count_test_runs(
                db,
                filter,
                organization_id,
                user_id,
                has_experiment=has_experiment,
                has_annotations=has_annotations,
                trigger=trigger,
                endpoint_id=endpoint_id,
                group_batches=group_batches,
                in_batch=in_batch,
            )
        )

    # Attach accurate per-run pass/fail counts so list views (e.g. the test
    # runs grid pass-rate column) don't rely on the stale
    # ``attributes.completed_tests`` / ``failed_tests`` counters. Aggregated in
    # a single query to avoid the N+1 cost of one stats query per run.
    from rhesis.backend.app.crud.annotation import get_annotation_statistics_for_runs
    from rhesis.backend.jobs.execution.result_processor import (
        get_test_statistics_for_runs,
        inject_annotation_counts_into_serialized_runs,
    )

    run_ids = [run.id for run in results]
    organization_id = str(current_user.organization_id)
    # $select drops unselected fields after this returns, so don't compute them.
    fields = selected_fields(select)
    wants_stats = fields is None or "stats" in fields
    wants_usage = fields is None or "usage" in fields
    wants_counts = fields is None or "counts" in fields
    batch_page = None
    if group_batches:
        from rhesis.backend.app.services.test_run_batch import batch_list_page

        # Batch rows need their members' stats and usage, so both are always read here.
        batch_page = batch_list_page(db, results, organization_id)
        run_stats, usage_stats = batch_page.stats, batch_page.usage
    else:
        run_stats = (
            get_test_statistics_for_runs(db, run_ids, organization_id=organization_id)
            if wants_stats
            else {}
        )
        usage_stats = (
            test_run_crud.get_usage_statistics_for_runs(
                db, run_ids, organization_id=organization_id
            )
            if wants_usage
            else {}
        )
    sources = rescore_sources(db, results)
    serialized = []
    for run in results:
        item = schemas.TestRunDetail.model_validate(run).model_dump(mode="json")
        run_id = str(item.get("id"))
        source = sources.get(run_id)
        item["rescore_source"] = source.model_dump(mode="json") if source else None
        if wants_stats:
            item["stats"] = run_stats.get(
                run_id,
                {"total": 0, "passed": 0, "failed": 0, "errors": 0, "cancelled": 0},
            )
        if wants_usage:
            item["usage"] = usage_stats.get(run_id, test_run_crud.empty_usage())
        serialized.append(item)
    if wants_counts:
        annotation_stats = get_annotation_statistics_for_runs(db, run_ids)
        inject_annotation_counts_into_serialized_runs(serialized, annotation_stats)
    if batch_page is not None:
        from rhesis.backend.app.services.test_run_batch import fold_batch_rows

        fold_batch_rows(serialized, batch_page)
    return JSONResponse(content=serialized)


@router.get("/{test_run_id}", response_model=schemas.TestRunDetail)
def read_test_run(
    test_run_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get a specific test run by ID with its related objects"""
    organization_id, user_id = tenant_context
    db_test_run = test_run_crud.get_test_run(
        db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )
    if db_test_run is None:
        raise HTTPException(status_code=404, detail="Test run not found")
    detail = schemas.TestRunDetail.model_validate(db_test_run)
    detail.rescore_source = rescore_sources(db, [db_test_run]).get(str(db_test_run.id))
    return detail


def _dev_run(db: Session, test_run_id: UUID, tenant_context) -> models.TestRun:
    """The run for the coding-agent tools, or their 404."""
    organization_id, user_id = tenant_context
    db_test_run = test_run_crud.get_test_run(
        db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )
    if db_test_run is None:
        raise DevWorkProblem(
            404,
            DevRunError.RUN_NOT_FOUND,
            "No test run with this id in a project you can read.",
            "Pass the run id `rhesis run` printed.",
        )
    return db_test_run


@router.get("/{test_run_id}/summary", **capability(Permission.TestRun.READ))
def read_test_run_summary(
    test_run_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """A run in under 1,500 tokens for a coding agent: progress while it goes, then the code
    it ran on, pass counts per metric, the top failure groups, warnings and a link."""
    return run_summary(db, _dev_run(db, test_run_id, tenant_context))


@router.get("/{test_run_id}/failure_groups", **capability(Permission.TestRun.READ))
def read_test_run_failure_groups(
    test_run_id: UUID,
    key: Optional[str] = Query(None, max_length=16, description="One group, with 10 samples"),
    skip: int = Query(0, ge=0),
    limit: int = Query(FAILURE_PAGE_SIZE, ge=1, le=50),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """A run's failures grouped by cause, most failing first, with sample trace and span ids.
    With ``key``, that one group with up to 10 samples and each sample's reason."""
    db_test_run = _dev_run(db, test_run_id, tenant_context)
    return run_failure_groups(db, db_test_run, key=key, skip=skip, limit=limit)


# Stores the comparison on the run, so a read-only token uses GET instead.
@router.post("/{test_run_id}/comparisons", **capability(Permission.TestRun.UPDATE))
def compare_test_run(
    test_run_id: UUID,
    body: CompareRunsRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Compare a run with a baseline against noise: better, worse, not distinguishable, or
    too few tests, per metric and overall, with flipped tests and effect changes."""
    db_test_run = _dev_run(db, test_run_id, tenant_context)
    return compare_runs(db, db_test_run, body.baseline)


@router.get("/{test_run_id}/comparisons", **capability(Permission.TestRun.READ))
def read_test_run_comparison(
    test_run_id: UUID,
    baseline: UUID = Query(..., description="The baseline run's id"),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """The verdict of this run against *baseline*: the stored one, else computed without
    storing it. For the comparison page."""
    db_test_run = _dev_run(db, test_run_id, tenant_context)
    return read_comparison(db, db_test_run, str(baseline))


@router.get("/{test_run_id}/requirements", response_model=List[schemas.Requirement])
def get_test_run_requirements(
    test_run_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),  # SECURITY: Extract tenant context
    current_user: User = Depends(require_current_user_or_token),
):
    """Get requirements that have test results for this test run with organization filtering"""
    organization_id, user_id = tenant_context  # SECURITY: Get tenant context
    requirements = test_run_crud.get_test_run_requirements(
        db, test_run_id=test_run_id, organization_id=organization_id
    )
    return requirements


@router.get("/{test_run_id}/metrics", response_model=List[str])
def get_test_run_metrics(
    test_run_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get distinct metric names actually evaluated in this test run's results"""
    organization_id, _user_id = tenant_context
    return test_run_crud.get_test_run_metrics(
        db, test_run_id=test_run_id, organization_id=organization_id
    )


@router.get("/{test_run_id}/verdict-matrix", response_model=schemas.VerdictMatrix)
def get_verdict_matrix(
    test_run_id: UUID,
    columns: Optional[str] = Query(None),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get the encoded verdict grid (metric rows x test columns) for this test run.

    Pass ``?columns=none`` to omit the test id column list -- the live
    summary view only needs it on first load, not on every WebSocket-
    triggered refetch.
    """
    organization_id, user_id = tenant_context
    db_test_run = test_run_crud.get_test_run_for_verdict_matrix(
        db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )
    if db_test_run is None:
        raise HTTPException(status_code=404, detail="Test run not found")
    return services_test_run.get_verdict_matrix(db, db_test_run, columns=columns)


@router.get(
    "/{test_run_id}/has-comparison-runs", response_model=schemas.TestRunComparisonRunsResponse
)
def get_has_comparison_runs(
    test_run_id: UUID,
    test_set_id: UUID = Query(...),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Whether another test run exists on ``test_set_id`` -- gates the Compare FAB.

    Takes ``test_set_id`` from the caller (who already has it off the run detail
    response's ``test_set_id``) rather than re-fetching the run,
    so this costs exactly one query. See ``test_run_crud.has_sibling_test_runs``.
    """
    organization_id, _user_id = tenant_context
    return {
        "has_comparison_runs": test_run_crud.has_sibling_test_runs(
            db,
            test_set_id=test_set_id,
            exclude_run_id=test_run_id,
            organization_id=organization_id,
        )
    }


@router.put("/{test_run_id}", response_model=schemas.TestRun)
@handle_database_exceptions(
    entity_name="test run", custom_unique_message="Test run with this configuration already exists"
)
def update_test_run(
    test_run_id: UUID,
    test_run: schemas.TestRunUpdate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Update an existing test run."""
    organization_id, user_id = tenant_context
    db_test_run = test_run_crud.get_test_run(
        db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )
    if db_test_run is None:
        raise HTTPException(status_code=404, detail="Test run not found")

    return test_run_crud.update_test_run(
        db=db,
        test_run_id=test_run_id,
        test_run=test_run,
        organization_id=organization_id,
        user_id=user_id,
    )


@router.delete("/bulk", response_model=schemas.TestRunBulkDeleteResponse)
def bulk_delete_test_runs(
    request: schemas.TestRunBulkDeleteRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete multiple test runs at once.

    Only the creator of a test run may delete it -- ids that exist but belong
    to someone else land in "forbidden_ids", not silently skipped or deleted,
    same rule as the single-item delete route below. Active runs (Queued or
    Progress) among the ones actually deleted have their Celery task revoked.

    Registered before /{test_run_id} below -- FastAPI matches routes in
    registration order, so a literal /bulk path must come first or a
    /{test_run_id}-shaped route would swallow it (treating "bulk" as an id).
    """
    from rhesis.backend.celery.core import app as celery_app

    organization_id, user_id = tenant_context
    active_statuses = {RunStatus.QUEUED.value, RunStatus.PROGRESS.value}
    task_ids_by_run = test_run_crud.get_test_run_task_ids(
        db, request.test_run_ids, organization_id=organization_id, user_id=user_id
    )

    result = test_run_crud.bulk_delete_test_runs(
        db=db,
        test_run_ids=request.test_run_ids,
        organization_id=organization_id,
        user_id=user_id,
    )

    for deleted_id in result["deleted_ids"]:
        status_name, task_id = task_ids_by_run.get(UUID(deleted_id), (None, None))
        if status_name in active_statuses and task_id:
            celery_app.control.revoke(task_id)

    return result


@router.delete("/{test_run_id}", response_model=schemas.TestRun)
def delete_test_run(
    test_run_id: UUID,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete a test run.

    Only the creator may delete their own test run (object-level :own gate).
    If the run is still active (Queued or Progress) its Celery task is revoked
    before the record is removed so the worker does not continue executing a
    run that no longer exists in the database.
    """
    from rhesis.backend.celery.core import app as celery_app

    organization_id, user_id = tenant_context
    db_test_run = test_run_crud.get_test_run(
        db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )
    if db_test_run is None:
        raise HTTPException(status_code=404, detail="Test run not found")

    require_object(
        request,
        current_user,
        Permission.TestRun.DELETE_OWN,
        db_test_run,
        db=db,
        detail="Not authorized to delete this test run",
    )

    active_statuses = {RunStatus.QUEUED.value, RunStatus.PROGRESS.value}
    current_status = db_test_run.status.name if db_test_run.status else None
    if current_status in active_statuses:
        task_id = (db_test_run.attributes or {}).get("task_id")
        if task_id:
            celery_app.control.revoke(task_id)

    return test_run_crud.delete_test_run(
        db=db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )


@router.post(
    "/{test_run_id}/cancel", response_model=schemas.TestRun, **capability(Permission.TestRun.UPDATE)
)
def cancel_test_run(
    test_run_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Cancel a queued or in-progress test run.

    Adds the underlying Celery task to the broker's revoke set when a task_id
    is present in the run's attributes (no signal is sent; the worker checks the
    revoke set cooperatively via the cancellation watchdog).  The status is
    immediately set to Cancelled so the caller sees the new state without
    waiting for the worker to acknowledge.
    """
    from rhesis.backend.celery.core import app as celery_app
    from rhesis.backend.jobs.execution.run import update_test_run_status

    organization_id, user_id = tenant_context
    db_test_run = test_run_crud.get_test_run(
        db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )
    if db_test_run is None:
        raise HTTPException(status_code=404, detail="Test run not found")

    current_status = db_test_run.status.name if db_test_run.status else None
    cancellable_statuses = {RunStatus.QUEUED.value, RunStatus.PROGRESS.value}
    if current_status not in cancellable_statuses:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot cancel a test run with status '{current_status}'",
        )

    task_id = (db_test_run.attributes or {}).get("task_id")
    if task_id:
        # Broadcast revoke to all workers so the task is skipped if still
        # queued. We do NOT pass terminate=True because the worker uses a
        # thread pool — SIGTERM targets the whole process, not the thread.
        # Cancellation of an already-running batch relies on the early-exit
        # check at the top of execute_test_run.
        celery_app.control.revoke(task_id)

    update_test_run_status(db, db_test_run, RunStatus.CANCELLED.value)

    return test_run_crud.get_test_run(
        db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )


@router.post(
    "/{test_run_id}/rescore",
    response_model=RescoreOut,
    **capability(Permission.TestRun.UPDATE),
    dependencies=[per_user_rate_limit(EXECUTION_RATE_LIMIT)],
)
def rescore_test_run_endpoint(
    test_run_id: UUID,
    request: schemas.TestRunRescoreRequest = Body(default_factory=schemas.TestRunRescoreRequest),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    _job_capacity: None = Depends(require_job_capacity),
):
    """Start a new run that judges this run's traces again, without calling the endpoint.

    Each result is judged as its test read when it ran. ``metrics`` picks the metrics (else
    every scope's, as a run); ``evaluation_model_id`` picks the judge. The run's results stay.
    """
    from rhesis.backend.app.services.rescore import InvalidRescore, rescore_test_run

    organization_id, user_id = tenant_context
    try:
        metrics = run_metric_entries(db, organization_id, request.metrics)
        source = test_run_crud.get_test_run(
            db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
        )
        if source is None:
            raise HTTPException(status_code=404, detail="Test run not found")
        task, test_run = rescore_test_run(
            db,
            current_user,
            source,
            metrics=metrics,
            evaluation_model_id=request.evaluation_model_id,
        )
    except InvalidRescore as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except Exception as e:
        raise handle_execution_error(e, operation="re-score this test run") from e
    return RescoreOut(
        test_run_id=test_run.id,
        test_run_name=test_run.name,
        task_id=task.id,
        source_run_id=source.id,
    )


@router.post(
    "/{test_run_id}/run-again",
    response_model=RunAgainOut,
    **capability(Permission.TestRun.EXECUTE),
    dependencies=[per_user_rate_limit(EXECUTION_RATE_LIMIT)],
)
def run_test_run_again(
    test_run_id: UUID,
    request: RunAgainRequest = Body(default_factory=RunAgainRequest),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_EXECUTIONS)),
    _job_capacity: None = Depends(require_job_capacity),
):
    """Start a new run with this run's settings, optionally only its failed and errored
    tests, with the parameter versions it ran with or the current ones."""
    from rhesis.backend.app.services.run_again import NothingToRunAgain, run_again

    organization_id, user_id = tenant_context
    test_run = test_run_crud.get_test_run(
        db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )
    if test_run is None:
        raise HTTPException(status_code=404, detail="Test run not found")
    try:
        return run_again(
            db,
            current_user,
            test_run,
            failures_only=request.failures_only,
            versions=request.parameter_versions,
        )
    except NothingToRunAgain as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except Exception as e:
        raise handle_execution_error(e, operation="run the test run again") from e


@router.post(
    "/batches/{batch_id}/run-again",
    response_model=BatchRunAgainOut,
    **capability(Permission.TestRun.EXECUTE),
    dependencies=[per_user_rate_limit(EXECUTION_RATE_LIMIT)],
)
def run_test_run_batch_again(
    batch_id: UUID,
    request: RunAgainRequest = Body(default_factory=RunAgainRequest),
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_EXECUTIONS)),
    _job_capacity: None = Depends(require_job_capacity),
):
    """Start a new batch with each of this batch's runs' settings. A batch of a set tag runs
    the sets carrying that tag now. With ``failures_only``, only the runs with failed or
    errored tests start, each with only those tests."""
    from rhesis.backend.app.services.run_again import NothingToRunAgain, run_batch_again

    runs = test_run_crud.get_batch_runs(db, [str(batch_id)])
    if not runs:
        raise HTTPException(status_code=404, detail="Test run batch not found")
    try:
        return run_batch_again(
            db,
            current_user,
            runs,
            failures_only=request.failures_only,
            versions=request.parameter_versions,
        )
    except NothingToRunAgain as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except Exception as e:
        raise handle_execution_error(e, operation="run the batch again") from e


@router.get("/{test_run_id}/download", response_class=StreamingResponse)
def download_test_run_results(
    test_run_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Download test run results as CSV"""
    try:
        organization_id, user_id = tenant_context
        # Check if test run exists and user has access
        db_test_run = test_run_crud.get_test_run(
            db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
        )
        if db_test_run is None:
            raise HTTPException(status_code=404, detail="Test run not found")

        # Get test results data
        test_results_data = get_test_results_for_test_run(
            db, test_run_id, organization_id=str(current_user.organization_id)
        )

        # Convert to CSV
        csv_data = test_run_results_to_csv(test_results_data)

        # Create response
        response = StreamingResponse(iter([csv_data]), media_type="text/csv")
        response.headers["Content-Disposition"] = attachment_disposition(
            f"test_run_{test_run_id}_results.csv"
        )
        return response

    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.get("/{test_run_id}/traces", response_model=TraceListResponse)
def get_test_run_traces(
    test_run_id: UUID,
    limit: int = Query(100, ge=1, le=1000, description="Results per page"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
) -> TraceListResponse:
    """
    Get all traces associated with a test run.

    Returns traces from all test executions within this test run,
    useful for debugging and analyzing test execution requirement.

    **Authentication**: Requires valid user session or API key

    **Pagination**:
    - `limit`: Number of results per page (default: 100, max: 1000)
    - `offset`: Number of results to skip (default: 0)

    Returns:
        Paginated list of trace summaries for this test run
    """
    organization_id, user_id = tenant_context

    # Verify test run exists and user has access
    db_test_run = test_run_crud.get_test_run(
        db, test_run_id=test_run_id, organization_id=organization_id, user_id=user_id
    )
    if db_test_run is None:
        raise HTTPException(status_code=404, detail="Test run not found")

    # Older runs carry no project_id of their own.
    project_id = db_test_run.project_id or (
        db_test_run.endpoint.project_id if db_test_run.endpoint else None
    )
    if not project_id:
        raise HTTPException(
            status_code=500,
            detail=f"Test run {test_run_id} has no associated project",
        )
    project_id = str(project_id)

    # Single DB query returns TraceRow(trace, span_count, total) per row
    rows = query_traces(
        db=db,
        organization_id=organization_id,
        project_id=project_id,
        root_spans_only=True,
        trace_source=TraceSource.TEST,
        test_run_id=str(test_run_id),
        limit=limit,
        offset=offset,
    )

    total = rows[0].total if rows else 0

    summaries = trace_summaries(db, rows)

    return TraceListResponse(
        traces=summaries,
        total=total,
        limit=limit,
        offset=offset,
    )
