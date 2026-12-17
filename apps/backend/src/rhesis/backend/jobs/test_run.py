"""The Celery task that executes a test run; the work itself is in ``execution/``."""

import logging
from uuid import UUID

from rhesis.backend.app.crud.test_run import get_test_run
from rhesis.backend.app.database import get_db_with_tenant_variables
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.services.rescore import rescore_of
from rhesis.backend.app.services.usage import dispatch_accrual
from rhesis.backend.app.usage_attribution import run_usage_attribution
from rhesis.backend.celery.core import app
from rhesis.backend.jobs.base import SilentJob
from rhesis.backend.jobs.enums import RunStatus
from rhesis.backend.jobs.execution.orchestration import execute_test_cases
from rhesis.backend.jobs.execution.rescore import execute_rescore
from rhesis.backend.jobs.execution.run import TestExecutionError, update_test_run_status
from rhesis.backend.jobs.utils import (
    create_task_result,
    update_test_run_with_error,
    validate_task_parameters,
)

logger = logging.getLogger(__name__)


def _make_on_test_phase(self, test_run, org_id, user_id, project_id, total_tests):
    """Build the in-flight phase callback for the verdict grid's live columns.

    Tracks generating/evaluating test ids locally (there is no shared
    ExecutionContext between the batch and sequential paths) and emits a
    TestRunProgressed tick on every transition -- cheap to call at this
    frequency because TestRunSink coalesces publishes per test run at 500ms;
    this call site is not where the volume reduction happens.

    Also stamps each transition's moment into the timing cache, which is what
    lets the Summary grid animate from real execution timing instead of a
    scripted sweep. That write is dispatched off-thread (record_phase_async)
    rather than issued inline: batch execution runs many tests concurrently
    as coroutines on one shared event loop, and a synchronous Redis
    round-trip here would block every other in-flight test for its duration.
    See services/test_run_timing.py.
    """
    from datetime import datetime, timezone

    from rhesis.backend.app.services.test_run_timing import TestPhase, record_phase_async

    generating_ids: set = set()
    evaluating_ids: set = set()
    # A set, not a counter: a recovery pass re-runs a test through the whole
    # generating -> evaluating -> done cycle, and counting each "done" would
    # push completed past total.
    completed_ids: set = set()

    # Read once here rather than inside the callback: after the run's first
    # commit the ORM object is expired, and touching it from a worker thread
    # would refresh it off-session.
    test_run_id = str(test_run.id)

    def _on_test_phase(test_id: str, phase: TestPhase) -> None:
        if phase == TestPhase.GENERATING:
            generating_ids.add(test_id)
            evaluating_ids.discard(test_id)
        elif phase == TestPhase.EVALUATING:
            generating_ids.discard(test_id)
            evaluating_ids.add(test_id)
        elif phase == TestPhase.DONE:
            completed_ids.add(test_id)
            generating_ids.discard(test_id)
            evaluating_ids.discard(test_id)

        record_phase_async(test_run_id, test_id, phase)

        try:
            from rhesis.backend.events import emit
            from rhesis.backend.events.correlation import resolve_ids
            from rhesis.backend.events.types import TestRunProgressed

            trace_id, span_id = resolve_ids()
            emit(
                TestRunProgressed(
                    occurred_at=datetime.now(timezone.utc),
                    organization_id=UUID(org_id),
                    project_id=UUID(project_id) if project_id else None,
                    user_id=UUID(user_id) if user_id else None,
                    trace_id=trace_id,
                    span_id=span_id,
                    celery_task_id=getattr(self.request, "id", None),
                    entity_type="test_run",
                    entity_id=test_run.id,
                    source="execute_test_run",
                    completed=len(completed_ids),
                    total=total_tests,
                    generating_test_ids=[UUID(tid) for tid in generating_ids],
                    evaluating_test_ids=[UUID(tid) for tid in evaluating_ids],
                )
            )
        except Exception:
            logger.debug("TestRunProgressed emit failed", exc_info=True)

    return _on_test_phase


@app.task(
    base=SilentJob,
    name="rhesis.backend.jobs.execute_test_run",
    bind=True,
    display_name="Test Set Execution",
)
def execute_test_run(self, test_run_id: str):
    """Execute a Queued test run: every test of its set, with the settings on the run."""
    is_valid, error_msg = validate_task_parameters(test_run_id=test_run_id)
    if not is_valid:
        self.log_with_context("error", "Parameter validation failed", error=error_msg)
        raise ValueError(error_msg)

    self.log_with_context("info", "Starting test run execution", test_run_id=test_run_id)
    org_id, user_id, project_id = self.get_tenant_context()
    retries = getattr(self.request, "retries", 0)

    try:
        with get_db_with_tenant_variables(org_id or "", user_id or "", project_id or "") as db:
            test_run = get_test_run(db, UUID(test_run_id), organization_id=org_id)
            if test_run is None:
                # Deleted before a worker picked it up: a terminal no-op, not a retry.
                from celery.exceptions import Ignore

                self.log_with_context("info", f"Test run {test_run_id} no longer exists")
                raise Ignore()
            rescore = rescore_of(test_run)
            if rescore is None and test_run.test_set_id is None:
                raise ValueError(f"Test run {test_run_id} has no test set")

            # The run may have been cancelled while sitting in the queue.
            current_status = test_run.status.name if test_run.status else None
            if current_status == RunStatus.CANCELLED.value:
                self.log_with_context(
                    "info", f"Test run {test_run_id} was cancelled before it started, skipping"
                )
                return create_task_result(self.request.id, test_run_id, status="cancelled")

            test_run.attributes = dict(test_run.attributes or {})
            test_run.attributes["task_id"] = self.request.id
            update_test_run_status(db, test_run, RunStatus.PROGRESS.value)
            db.commit()
            self.set_entity("TestRun", test_run_id)

            # create_test_run counted the tests up front.
            total_tests = (test_run.attributes or {}).get("total_tests", 0)
            self.set_progress(0, total_tests)

            context_parts = [f"{total_tests} tests"]
            if test_run.test_set is not None:
                context_parts.append(f"from '{test_run.test_set.name}'")
            if test_run.endpoint is not None:
                context_parts.append(f"against '{test_run.endpoint.name}'")
            self.emit(f"Executing {' '.join(context_parts)}")

            on_test_phase = _make_on_test_phase(
                self, test_run, org_id, user_id, project_id, total_tests
            )
            # Tallies the run's own Penelope and judge calls for its cost.
            with run_usage_attribution(str(test_run.id)):
                if rescore is not None:
                    result = execute_rescore(
                        db, test_run, rescore, on_progress=self.set_progress, on_emit=self.emit
                    )
                else:
                    result = execute_test_cases(
                        db,
                        test_run,
                        on_progress=self.set_progress,
                        on_emit=self.emit,
                        on_test_phase=on_test_phase,
                    )
            self.emit("Execution complete")

            # Accrued for the tests this run actually processed, not the set's live count.
            dispatch_accrual(org_id, QuotaResource.TEST_EXECUTIONS, result.get("total_tests", 0))

        result_copy = result.copy()
        result_copy.pop("test_run_id", None)
        final_result = create_task_result(self.request.id, test_run_id, **result_copy)
        self.log_with_context(
            "info",
            "Test run execution completed successfully",
            test_run_id=test_run_id,
            total_tests=result.get("total_tests", 0),
        )
        return final_result

    except Exception as e:
        self.log_with_context(
            "error",
            "Error executing test run",
            test_run_id=test_run_id,
            error=str(e),
            exception_type=type(e).__name__,
        )
        with get_db_with_tenant_variables(org_id or "", user_id or "", project_id or "") as db:
            test_run = get_test_run(db, UUID(test_run_id), organization_id=org_id)
            if test_run and not update_test_run_with_error(db, test_run, str(e)):
                self.log_with_context("error", "Failed to update test run status")

        if retries >= self.max_retries:
            self.log_with_context(
                "warning", "Maximum retries reached, giving up", max_retries=self.max_retries
            )
            raise TestExecutionError(f"Failed after {self.max_retries} retries: {str(e)}")
        raise
