"""The one execution engine: a run is a list of plays, each a test at one repeat.

One Celery job runs them all on one async loop under a concurrency limit (``loop.py``);
sequential mode is a limit of 1. Each play converses with the endpoint, is judged on its
trace and is written (``play.py``). Three phases: pre-fetch (``context.py``), the loop, then
error rows for plays that never wrote one and the results collection.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.jobs.enums import RunStatus
from rhesis.backend.jobs.execution.engine.context import (
    ExecutionContext,
    execution_mode,
    prefetch_execution_context,
    timeout_warnings,
)
from rhesis.backend.jobs.execution.engine.loop import run_loop
from rhesis.backend.jobs.execution.engine.play import Play
from rhesis.backend.jobs.execution.engine.profiling import ResourceSnapshot, log_run_report
from rhesis.backend.jobs.execution.shared import (
    create_execution_result,
    error_test_output,
    is_task_revoked,
    run_deadline,
    run_on_thread_loop,
    trigger_results_collection,
    update_test_run_start,
)

__all__ = ["run_plays", "plays_of", "ExecutionContext", "Play"]

logger = logging.getLogger(__name__)


def plays_of(tests: List[Test], repeats: int) -> List[Play]:
    """Every test once per repeat, repeat-major, so a stopped run has whole repeats."""
    return [Play(str(test.id), r) for r in range(repeats) for test in tests]


def _persist_failed_results(ctx: ExecutionContext, results: List[Dict[str, Any]]) -> None:
    """Write an error row for each play that failed without writing one.

    After the recovery passes. Rows already there (a play a recovery pass wrote, or one being
    saved when the run was cut off) are left alone, so no play gets two.
    """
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
    data = ctx.test_data.get(test_id)
    if not data:
        logger.warning(f"Cannot persist error record for {test_id}: no pre-fetched test")
        return
    # Same shape as an endpoint's error response: ``error`` a flag, the text in ``output``.
    error_output = error_test_output(result.get("error", "Execution failed"))
    # Only when the target is to blame: EndpointService tags its own exceptions
    # internal_error/500, and the UI would send the user debugging a service that never
    # saw the request.
    if result.get("error_type") and result["error_type"] != INTERNAL_ERROR_TYPE:
        error_output["error_type"] = result["error_type"]
        if result.get("status_code") is not None:
            error_output["status_code"] = result["status_code"]
    play = Play(test_id, result.get("repeat_index", 0))
    try:
        persist_result(ctx, play, data["test"], error_output, {}, [], db=db)
    except Exception as e:
        logger.warning(f"Failed to persist error record for {test_id}: {e}")


def _mark_test_run_cancelled(ctx: ExecutionContext) -> None:
    """Set the run to Cancelled after a revoke stopped it mid-flight.

    ``revoke()`` without terminate never fires task_revoked for a started task, so nothing
    else writes the terminal status. Its own session: the job's closed before the loop.
    """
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


def _record_timeout_warnings(
    session: Session, ctx: ExecutionContext, test_count: int, on_emit=None
) -> None:
    """Tell the user, on the run and in its activity log, when a limit may stop tests early."""
    from rhesis.backend.app import schemas
    from rhesis.backend.app.crud.test_run import update_test_run

    # A warning about the run must never be what stops it.
    try:
        warnings = timeout_warnings(ctx, test_count)
    except Exception as e:
        logger.warning(f"Could not check timeout limits on {ctx.test_run.id}: {e}")
        return
    if not warnings:
        return
    for warning in warnings:
        logger.warning(f"Test run {ctx.test_run.id}: {warning}")
        if on_emit:
            on_emit(f"Warning: {warning}")

    try:
        attributes = dict(ctx.test_run.attributes or {})
        # A redelivered run comes through here again; keep each warning once.
        attributes["warnings"] = list(dict.fromkeys([*attributes.get("warnings", []), *warnings]))
        # The run's own owner: update_item writes the user_id it is given onto the row.
        run_user_id = ctx.test_run.user_id
        update_test_run(
            session,
            ctx.test_run.id,
            schemas.TestRunUpdate(attributes=attributes),
            organization_id=ctx.organization_id or None,
            user_id=str(run_user_id) if run_user_id else None,
        )
        ctx.test_run.attributes = attributes
    except Exception as e:
        session.rollback()
        logger.warning(f"Could not record timeout warnings on {ctx.test_run.id}: {e}")


def _summary(results: List[Dict[str, Any]]) -> str:
    counts = {
        status: sum(1 for r in results if r.get("status") == status)
        for status in ("succeeded", "failed", "endpoint_error", "cancelled")
    }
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
    on_progress=None,
    on_emit=None,
    on_test_phase=None,
) -> Dict[str, Any]:
    """Run every play of ``test_run`` and hand the results to the results collection."""
    from rhesis.backend.app.services.run_config import run_config_of
    from rhesis.backend.app.services.test_set import run_repeats

    start_time = datetime.now(timezone.utc)
    mode = execution_mode(test_run)
    plays = plays_of(tests, run_repeats(run_config_of(test_run)))
    update_test_run_start(session, test_run, mode, len(plays), start_time)

    ctx = prefetch_execution_context(session, test_run, tests)
    ctx.celery_task_id = (test_run.attributes or {}).get("task_id")
    ctx.deadline = run_deadline()

    # Release the connection: everything the loop needs is in ctx (models are expunged), and
    # a connection idle through a long loop starves the writer.
    session.commit()
    _record_timeout_warnings(session, ctx, len(ctx.test_data), on_emit)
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
    if on_emit and ctx.deadline_exceeded:
        on_emit("Run time limit reached, remaining tests stopped")
    if on_emit:
        on_emit(_summary(results))

    wall_time_ms = (datetime.now(timezone.utc) - start_time).total_seconds() * 1000
    log_run_report(
        before=snap_before,
        after=ResourceSnapshot.take(),
        wall_time_ms=wall_time_ms,
        total_plays=total,
        results=results,
        concurrency=ctx.batch_concurrency,
        test_run_id=str(test_run.id),
    )

    cancelled = ctx.cancelled or is_task_revoked(ctx.celery_task_id)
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
