import logging
from datetime import datetime, timezone
from typing import Any, Dict

from sqlalchemy import event
from sqlalchemy.orm import Session

from rhesis.backend.app import schemas
from rhesis.backend.app.crud import test_run as test_run_crud
from rhesis.backend.app.error_handlers import UserFacingError
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.run_models import check_run_models
from rhesis.backend.app.utils.crud_utils import get_or_create_status
from rhesis.backend.jobs.enums import RunStatus

logger = logging.getLogger(__name__)


class TestExecutionError(UserFacingError):
    """Exception raised for errors during test execution."""

    pass


def draft_run(
    *,
    organization_id: Any,
    user_id: Any,
    endpoint_id: Any,
    test_set: Any,
    run_config: Dict[str, Any],
    schedule_id: Any = None,
    project_id: Any = None,
) -> TestRun:
    """A run not yet in the session, for planning before it is created. A run with no test
    set (a production re-score) names its project."""
    return TestRun(
        organization_id=organization_id,
        user_id=user_id,
        project_id=project_id or getattr(test_set, "project_id", None),
        endpoint_id=endpoint_id,
        test_set_id=getattr(test_set, "id", None),
        test_set=test_set,
        schedule_id=schedule_id,
        run_config=run_config,
    )


def snapshot_metric_plan(
    session: Session, test_run: TestRun, user_id: str | None
) -> Dict[str, Any] | None:
    """Build the run's metric plan (jobs/execution/metric_plan.py) before any test runs.

    Best-effort. On failure it returns ``None``, the run still dispatches, and
    get_verdict_matrix rebuilds a grid from recorded results instead.
    """
    if test_run.test_set is None:
        return None

    from rhesis.backend.jobs.execution.metric_plan import build_metric_plan

    # SAVEPOINT: a DB error inside the plan would otherwise abort the caller's transaction.
    nested = session.begin_nested()
    try:
        plan = build_metric_plan(
            session,
            test_run,
            test_run.test_set,
            organization_id=str(test_run.organization_id),
            user_id=user_id,
        )
        nested.commit()
        return plan
    except Exception:
        nested.rollback()
        logger.warning(
            "Failed to build metric plan for a run of %s", test_run.test_set_id, exc_info=True
        )
        return None


def plan_run_for_user(session: Session, test_run: TestRun, user: User) -> Dict[str, Any] | None:
    """Build the metric plan for a run *user* is starting, and refuse the run if a
    model it needs cannot be built. Pass the result to :func:`create_test_run`."""
    plan = snapshot_metric_plan(session, test_run, str(user.id))
    check_run_models(session, user, test_run, plan)
    return plan


def _planned_plays(session: Session, draft: TestRun) -> tuple[int, int]:
    """The tests a run will execute and how many times it plays each.

    A re-score judges every stored repeat of its source once, so its tests are those results.
    """
    from rhesis.backend.app.services.rescore import rescore_of, rescored_count
    from rhesis.backend.app.services.run_config import run_config_of
    from rhesis.backend.app.services.test_set import count_run_tests, run_repeats

    if rescore_of(draft) is not None:
        return rescored_count(session, draft), 1
    tests = count_run_tests(session, draft) if draft.test_set_id else 0
    return tests, run_repeats(run_config_of(draft))


def create_test_run(
    session: Session,
    draft: TestRun,
    *,
    task_id: str | None = None,
    metric_plan: Dict[str, Any] | None = None,
    attributes: Dict[str, Any] | None = None,
) -> TestRun:
    """Create the run *draft* describes, Queued, with its snapshots.

    *metric_plan* is the plan from :func:`plan_run_for_user`.
    """
    from rhesis.backend.app.services.dev_run.origin import stamp_dev_run
    from rhesis.backend.app.services.experiment import resolve_parameter_snapshot
    from rhesis.backend.app.services.run_config import run_config_of
    from rhesis.backend.app.services.version_info import apply_version_snapshot_to_run_attributes

    organization_id = str(draft.organization_id)
    status = get_or_create_status(
        session, RunStatus.QUEUED.value, "TestRun", organization_id=organization_id
    )
    tests, repeats = _planned_plays(session, draft)
    run_attributes = {
        **(attributes or {}),
        "task_state": RunStatus.QUEUED.value,
        # Known before execution starts, so the UI can show the total at once.
        "total_tests": tests * repeats,
    }
    if repeats > 1:
        # total_tests counts results to produce, so progress stays right with repeats.
        run_attributes["tests"] = tests
        run_attributes["repeats"] = repeats
    if task_id:
        run_attributes["task_id"] = task_id

    run_config = run_config_of(draft)
    apply_version_snapshot_to_run_attributes(
        session, endpoint_id=draft.endpoint_id, run_config=run_config, attributes=run_attributes
    )
    snapshot = resolve_parameter_snapshot(
        session,
        endpoint_id=draft.endpoint_id,
        run_config=run_config,
        organization_id=organization_id,
        user_id=str(draft.user_id or ""),
    )
    if metric_plan is not None:
        run_attributes["metric_plan"] = metric_plan

    test_run = test_run_crud.create_test_run(
        session,
        schemas.TestRunCreate(
            user_id=draft.user_id,
            organization_id=draft.organization_id,
            project_id=draft.project_id,
            status_id=status.id,
            endpoint_id=draft.endpoint_id,
            test_set_id=draft.test_set_id,
            schedule_id=draft.schedule_id,
            run_config=snapshot.run_config,
            attributes=run_attributes,
            experiment_id=snapshot.experiment_id,
        ),
        organization_id=organization_id,
        user_id=str(draft.user_id) if draft.user_id else None,
    )
    stamp_dev_run(session, test_run, run_config)
    return test_run


def update_test_run_status(
    session: Session, test_run: TestRun, status_name: str, error: str | None = None
) -> None:
    """
    Update the status of a test run.

    Args:
        session: Database session
        test_run: TestRun instance to update
        status_name: New status name (should match RunStatus enum values)
        error: Optional error message if the run failed
    """
    # Get the appropriate status record
    new_status = get_or_create_status(
        session, status_name, "TestRun", organization_id=str(test_run.organization_id)
    )

    # Build update data
    update_data = {"status_id": new_status.id}

    # Copy: SQLAlchemy misses in-place edits to a JSONB dict.
    test_run.attributes = dict(test_run.attributes or {})

    # Update attributes in memory before saving
    if error:
        test_run.attributes["error"] = error
        test_run.attributes["status"] = RunStatus.FAILED.value
        test_run.attributes["task_state"] = RunStatus.FAILED.value
    else:
        # Map the status name to the corresponding RunStatus enum value
        if status_name == RunStatus.COMPLETED.value:
            test_run.attributes["task_state"] = RunStatus.COMPLETED.value
        elif status_name == RunStatus.FAILED.value:
            test_run.attributes["task_state"] = RunStatus.FAILED.value
        elif status_name == RunStatus.PARTIAL.value:
            test_run.attributes["task_state"] = RunStatus.PARTIAL.value
        elif status_name == RunStatus.PROGRESS.value:
            test_run.attributes["task_state"] = RunStatus.PROGRESS.value
        elif status_name == RunStatus.QUEUED.value:
            test_run.attributes["task_state"] = RunStatus.QUEUED.value
        elif status_name == RunStatus.CANCELLED.value:
            test_run.attributes["task_state"] = RunStatus.CANCELLED.value

        # Update the status attribute consistently
        test_run.attributes["status"] = status_name

    now = datetime.now(timezone.utc).isoformat()
    test_run.attributes["updated_at"] = now

    if status_name in (
        RunStatus.QUEUED.value,
        RunStatus.PROGRESS.value,
        RunStatus.CANCELLED.value,
    ):
        # A retry, or cancelling one, drops the failed attempt's error.
        test_run.attributes.pop("error", None)
    if status_name in (RunStatus.QUEUED.value, RunStatus.PROGRESS.value):
        test_run.attributes.pop("completed_at", None)
    else:
        # Keep the time collect_results may have set.
        test_run.attributes.setdefault("completed_at", now)

    update_data["attributes"] = test_run.attributes

    # Use crud update operation
    test_run_crud.update_test_run(
        session,
        test_run.id,
        schemas.TestRunUpdate(**update_data),
        organization_id=str(test_run.organization_id) if test_run.organization_id else None,
        user_id=str(test_run.user_id) if test_run.user_id else None,
    )

    if status_name in _TERMINAL_RUN_STATUSES:
        _announce_when_committed(session, test_run, status_name)


_TERMINAL_RUN_STATUSES = frozenset(
    {
        RunStatus.COMPLETED.value,
        RunStatus.PARTIAL.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
    }
)


def _announce_when_committed(session: Session, test_run: TestRun, status_name: str) -> None:
    """Say the run is over once that is true for everyone, not just here.

    ``update_item`` flushes; the commit belongs to whoever owns the session.
    A listener opening its own session would not find the status it was told
    about, and a rollback would leave it told about an ending that never
    happened. So the announcement waits for the commit, and a rollback simply
    never makes it.

    The ids are read now rather than in the callback: the instance is expired
    by the commit that triggers it.
    """
    announcement = (
        test_run.id,
        test_run.organization_id,
        test_run.project_id,
        test_run.user_id,
        status_name,
    )

    def _announce(_session) -> None:
        _emit_run_finished(*announcement)

    event.listen(session, "after_commit", _announce, once=True)


def _emit_run_finished(run_id, organization_id, project_id, user_id, status_name: str) -> None:
    """One ``TestRunFinished``. Never raises: a listener's problem is not the run's."""
    try:
        from rhesis.backend.events import emit
        from rhesis.backend.events.correlation import resolve_ids
        from rhesis.backend.events.types import TestRunFinished

        trace_id, span_id = resolve_ids()
        emit(
            TestRunFinished(
                occurred_at=datetime.now(timezone.utc),
                organization_id=organization_id,
                project_id=project_id,
                user_id=user_id,
                trace_id=trace_id,
                span_id=span_id,
                entity_type="test_run",
                entity_id=run_id,
                source="test_run",
                status=status_name,
            )
        )
    except Exception:
        logger.warning("Could not announce the end of run %s", run_id, exc_info=True)
