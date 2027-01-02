import logging
from datetime import datetime, timezone
from typing import Any, Dict

from sqlalchemy import event
from sqlalchemy.orm import Session

from rhesis.backend.app import schemas
from rhesis.backend.app.crud import test_run as test_run_crud
from rhesis.backend.app.error_handlers import UserFacingError
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.run_models import check_run_models
from rhesis.backend.app.utils.crud_utils import get_or_create_status
from rhesis.backend.jobs.enums import RunStatus

logger = logging.getLogger(__name__)


class TestExecutionError(UserFacingError):
    """Exception raised for errors during test execution."""

    pass


#: Tells ``create_test_run`` to build the metric plan itself.
_BUILD_PLAN: Any = object()


def snapshot_metric_plan(
    session: Session, test_config: TestConfiguration, user_id: str | None
) -> Dict[str, Any] | None:
    """Build the run's metric plan (jobs/execution/metric_plan.py) before any test runs.

    Best-effort. On failure it returns ``None``, the run still dispatches, and
    get_verdict_matrix rebuilds a grid from recorded results instead.
    """
    if not test_config.test_set_id or test_config.test_set is None:
        return None

    from rhesis.backend.jobs.execution.metric_plan import build_metric_plan

    # SAVEPOINT, not a bare try: the plan runs several queries, and a DB
    # error in any of them (statement timeout, serialization failure)
    # aborts the surrounding transaction. Swallowing that without
    # rolling back would turn a skippable snapshot into an
    # InFailedSqlTransaction on the create_test_run that follows.
    nested = session.begin_nested()
    try:
        plan = build_metric_plan(
            session,
            test_config,
            test_config.test_set,
            organization_id=str(test_config.organization_id),
            user_id=user_id,
        )
        nested.commit()
        return plan
    except Exception:
        nested.rollback()
        logger.warning(
            f"Failed to build metric plan for test configuration {test_config.id}",
            exc_info=True,
        )
        return None


def plan_run_for_user(
    session: Session, test_config: TestConfiguration, user: User
) -> Dict[str, Any] | None:
    """Build the metric plan for a run *user* is starting, and refuse the run if a
    model it needs cannot be built. Pass the result to :func:`create_test_run`."""
    plan = snapshot_metric_plan(session, test_config, str(user.id))
    check_run_models(session, user, test_config, plan)
    return plan


def create_test_run(
    session: Session,
    test_config: TestConfiguration,
    task_info: Dict | None = None,
    current_user_id: str | None = None,
    initial_status: RunStatus = RunStatus.QUEUED,
    metric_plan: Dict[str, Any] | None = _BUILD_PLAN,
) -> TestRun:
    """Create a new test run with initial status and metadata.

    *metric_plan* is the plan from :func:`plan_run_for_user`. Left out, it is built here.
    """
    task_info = task_info or {}
    status = get_or_create_status(
        session,
        initial_status.value,
        "TestRun",
        organization_id=str(test_config.organization_id),
    )

    # Create the run with proper tenant context via the crud utility
    # Use current_user_id if provided (for re-runs), otherwise fall back to test_config.user_id
    executor_user_id = current_user_id if current_user_id else test_config.user_id

    # Count tests from the test set so the UI can show the total immediately
    total_tests = 0
    repeats = 1
    if test_config.test_set_id:
        from rhesis.backend.app.services.test_set import (
            count_test_set_tests,
            run_repeats,
            run_test_ids,
            tagged_test_filter,
            tagged_test_match,
        )

        total_tests = count_test_set_tests(
            session,
            test_config.test_set_id,
            tagged_test_filter(test_config.attributes),
            match=tagged_test_match(test_config.attributes),
            test_ids=run_test_ids(test_config.attributes),
        )
        repeats = run_repeats(test_config.attributes)

    # total_tests counts results to produce, so progress stays right with repeats.
    attributes = {
        "configuration_id": str(test_config.id),
        "task_state": initial_status.value,
        "total_tests": total_tests * repeats,
    }
    if repeats > 1:
        attributes["repeats"] = repeats
        attributes["tests"] = total_tests
    if task_info.get("id"):
        attributes["task_id"] = task_info["id"]
    if initial_status == RunStatus.PROGRESS:
        attributes["started_at"] = datetime.now(timezone.utc).isoformat()

    # Batch-run grouping (multi-experiment fan-out). Keys originate from
    # the request payload and live on test_configuration.attributes; we
    # lift them onto the run so each member can be discovered/grouped
    # without joining back through its configuration.
    raw_cfg_attrs = getattr(test_config, "attributes", None)
    cfg_attrs = raw_cfg_attrs if isinstance(raw_cfg_attrs, dict) else {}
    for batch_key in (
        "batch_id",
        "batch_size",
        "batch_index",
        "batch_experiments",
        "batch_set_tag",
        "batch_skipped",
        "schedule_id",
    ):
        if batch_key in cfg_attrs:
            attributes[batch_key] = cfg_attrs[batch_key]

    # Freeze the configured options onto the run. The configuration row is mutable and
    # re-executable, so reading it live let a later edit rewrite what this run claims it ran.
    from rhesis.backend.app.services.run_config import snapshot_run_config

    snapshot_run_config(test_config=test_config, attributes=attributes)

    # Record which version of the client's application this run tested, before the parameter
    # snapshot copies ``attributes`` into its own merged dict.
    from rhesis.backend.app.services.version_info import (
        apply_version_snapshot_to_run_attributes,
    )

    apply_version_snapshot_to_run_attributes(
        session, test_config=test_config, attributes=attributes
    )

    from rhesis.backend.app.services.experiment import apply_parameter_snapshot_to_run_attributes

    snapshot = apply_parameter_snapshot_to_run_attributes(
        session,
        test_config=test_config,
        attributes=attributes,
        organization_id=str(test_config.organization_id),
        user_id=str(executor_user_id) if executor_user_id else str(test_config.user_id or ""),
    )

    if metric_plan is _BUILD_PLAN:
        metric_plan = snapshot_metric_plan(
            session, test_config, str(executor_user_id) if executor_user_id else None
        )
    if metric_plan is not None:
        snapshot.attributes["metric_plan"] = metric_plan
        # The plan isn't served; what it left out is, for the Configuration tab.
        if metric_plan.get("left_out"):
            snapshot.attributes["left_out_metrics"] = metric_plan["left_out"]

    test_run_data = {
        "test_configuration_id": test_config.id,
        "user_id": executor_user_id,
        "organization_id": test_config.organization_id,
        "status_id": status.id,
        "attributes": snapshot.attributes,
        "experiment_id": snapshot.experiment_id,
    }

    test_run = test_run_crud.create_test_run(
        session,
        schemas.TestRunCreate(**test_run_data),
        organization_id=str(test_config.organization_id) if test_config.organization_id else None,
        user_id=str(executor_user_id) if executor_user_id else None,
    )
    from rhesis.backend.app.services.dev_run.origin import stamp_dev_run

    stamp_dev_run(session, test_run, cfg_attrs)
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
        announce_when_committed(session, test_run, status_name)


_TERMINAL_RUN_STATUSES = frozenset(
    {
        RunStatus.COMPLETED.value,
        RunStatus.PARTIAL.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
    }
)


def announce_when_committed(session: Session, test_run: TestRun, status_name: str) -> None:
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
