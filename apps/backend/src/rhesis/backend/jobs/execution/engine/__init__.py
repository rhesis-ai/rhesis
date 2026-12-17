"""The one execution engine: a run's plays (each test at each repeat) pre-fetched
(``context.py``), run on one async loop (``loop.py``, ``play.py``), then swept and collected."""

import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.test_output import error_output
from rhesis.backend.jobs.enums import ExecutionMode, RunStatus
from rhesis.backend.jobs.execution.engine.context import (
    ExecutionContext,
    prefetch_execution_context,
)
from rhesis.backend.jobs.execution.engine.limits import record_timeout_warnings
from rhesis.backend.jobs.execution.engine.loop import run_loop
from rhesis.backend.jobs.execution.engine.play import Play
from rhesis.backend.jobs.execution.engine.profiling import ResourceSnapshot, log_run_report
from rhesis.backend.jobs.execution.shared import (
    create_execution_result,
    is_task_revoked,
    run_deadline,
    run_on_thread_loop,
    trigger_results_collection,
    update_test_run_start,
)
from rhesis.sdk.spec import EndpointFailure, ErrorKind

__all__ = ["run_plays", "plays_of", "ExecutionContext", "Play"]

logger = logging.getLogger(__name__)


def plays_of(tests: List[Test], repeats: int) -> List[Play]:
    """Every test once per repeat, repeat-major, so a stopped run has whole repeats."""
    return [Play(str(test.id), r) for r in range(repeats) for test in tests]


def _persist_failed_results(ctx: ExecutionContext, results: List[Dict[str, Any]]) -> None:
    """An error row for each failed play that has no row yet, so none gets two."""
    from rhesis.backend.app.database import get_db_with_tenant_variables
    from rhesis.backend.app.models.test_result import TestResult

    failed = [r for r in results if r.get("status") == "failed"]
    if not failed:
        return
    try:
        with get_db_with_tenant_variables(
            ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
        ) as db:
            existing = {
                (str(row.test_id), row.repeat_index)
                for row in db.query(TestResult.test_id, TestResult.repeat_index).filter(
                    TestResult.test_run_id == ctx.test_run.id,
                    TestResult.test_id.in_({r["test_id"] for r in failed}),
                    TestResult.deleted_at.is_(None),
                )
            }
            for result in failed:
                if (result["test_id"], result.get("repeat_index", 0)) not in existing:
                    _persist_error_record(ctx, db, result)
    except Exception as e:
        logger.warning(f"Could not persist error records: {e}")


def _persist_error_record(ctx: ExecutionContext, db, result: dict) -> None:
    """Write one failed play's error row on *db*; a failed save rolls back only itself."""
    from rhesis.backend.app.services.invokers.common.errors import INTERNAL_ERROR_TYPE
    from rhesis.backend.jobs.execution.engine.persist import persist_result

    test_id = result["test_id"]
    test = ctx.test_data.get(test_id)
    if test is None:
        logger.warning(f"Cannot persist error record for {test_id}: no pre-fetched test")
        return
    # An endpoint failure only when the target is to blame: EndpointService tags its own
    # exceptions internal_error/500, and the UI would send the user debugging a service that
    # never saw the request.
    error_type = result.get("error_type")
    blames_target = bool(error_type) and error_type != INTERNAL_ERROR_TYPE
    message = result.get("error", "Execution failed")
    if blames_target:
        failure = EndpointFailure(
            message=message, error_type=error_type, status_code=result.get("status_code")
        )
        output = error_output(ErrorKind.ENDPOINT, message)
        output.error.failure = failure
    else:
        output = error_output(ErrorKind.RUN, message)
    play = Play(test_id, result.get("repeat_index", 0))
    try:
        persist_result(ctx, play, test, output, {}, [], db=db)
    except Exception as e:
        logger.warning(f"Failed to persist error record for {test_id}: {e}")


def _mark_test_run_cancelled(ctx: ExecutionContext) -> None:
    """Set the run Cancelled: a revoke without terminate never fires task_revoked for a
    started task, so nothing else writes it. Its own session: the job's closed."""
    from rhesis.backend.app.database import get_db_with_tenant_variables
    from rhesis.backend.jobs.execution.run import update_test_run_status

    try:
        with get_db_with_tenant_variables(
            ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
        ) as db:
            test_run = db.query(TestRun).filter(TestRun.id == ctx.test_run.id).first()
            if test_run is None:
                return
            update_test_run_status(db, test_run, RunStatus.CANCELLED.value)
            db.commit()
    except Exception as e:
        logger.warning(f"Could not mark test run {ctx.test_run.id} cancelled: {e}")


def _summary(counts: Counter) -> str:
    parts = [f"{counts['succeeded']} succeeded", f"{counts['failed']} failed"]
    # Apart from both: the endpoint rejected the call, the only fact that matters when a run
    # comes back empty.
    if counts["endpoint_error"]:
        parts.append(f"{counts['endpoint_error']} rejected by endpoint")
    if counts["cancelled"]:
        parts.append(f"{counts['cancelled']} cancelled")
    return f"Run complete: {', '.join(parts)}"


def run_plays(
    session: Session,
    test_run: TestRun,
    tests: List[Test],
    mode: ExecutionMode = ExecutionMode.PARALLEL,
    test_set: Any = None,
    on_progress=None,
    on_emit=None,
    on_test_phase=None,
) -> Dict[str, Any]:
    """Run every play of ``test_run`` and hand the results to the results collection."""
    from rhesis.backend.app.services.run_config import run_config_of
    from rhesis.backend.app.services.test_set import run_repeats

    start_time = datetime.now(timezone.utc)
    plays = plays_of(tests, run_repeats(run_config_of(test_run)))
    update_test_run_start(session, test_run, mode, len(plays), start_time)

    ctx = prefetch_execution_context(session, test_run, tests, mode, test_set)
    ctx.celery_task_id = (test_run.attributes or {}).get("task_id")
    ctx.deadline = run_deadline()

    # Release the connection: everything the loop needs is in ctx (models are expunged), and
    # a connection idle through a long loop starves the writer.
    session.commit()
    record_timeout_warnings(session, ctx, len(ctx.test_data), on_emit)
    session.commit()
    session.close()

    snap_before = ResourceSnapshot.take()
    logger.info(
        f"[ENGINE] Starting: {len(plays)} plays, {mode.value}, "
        f"concurrency={ctx.batch_concurrency}, timeout={ctx.per_test_timeout}s"
    )
    total = len(plays)
    # A test gone since dispatch was logged in prefetch and has no play.
    plays = [play for play in plays if play.test_id in ctx.test_data]
    results = run_on_thread_loop(run_loop(ctx, plays, on_emit=on_emit, on_test_phase=on_test_phase))
    # Before the results collection counts the rows.
    _persist_failed_results(ctx, results)

    # Plays that never wrote a row (skipped, cancelled) never ticked; this settles the count.
    if on_progress:
        on_progress(total, total)
    counts = Counter(result.get("status") for result in results)
    if on_emit and ctx.deadline_exceeded:
        on_emit("Run time limit reached, remaining tests stopped")
    if on_emit:
        on_emit(_summary(counts))

    wall_time_ms = (datetime.now(timezone.utc) - start_time).total_seconds() * 1000
    log_run_report(
        before=snap_before,
        after=ResourceSnapshot.take(),
        wall_time_ms=wall_time_ms,
        total_plays=total,
        counts=counts,
        concurrency=ctx.batch_concurrency,
        test_run_id=str(test_run.id),
    )

    # A revoke that arrived after every play had finished leaves a complete run, not a
    # cancelled one.
    cancelled = ctx.cancelled or (counts["cancelled"] > 0 and is_task_revoked(ctx.celery_task_id))
    if cancelled:
        # Before the collection, which keeps the status and still counts the finished tests.
        _mark_test_run_cancelled(ctx)
    if results:
        trigger_results_collection(test_run, results)

    return create_execution_result(
        test_run,
        total,
        mode,
        execution_time_total=wall_time_ms,
        **({"status": "cancelled"} if cancelled else {}),
    )
