"""
Batch async execution engine for test sets.

Replaces the Celery chord fan-out with a single Celery task that runs all
tests concurrently using asyncio.gather() with a configurable semaphore.
One Celery task = one worker slot per test set.

Public API:
    execute_tests_as_batch  — called from orchestration.py
    ExecutionContext         — re-exported for type hints
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.jobs.enums import ExecutionMode, RunStatus
from rhesis.backend.jobs.execution.batch.context import (
    ExecutionContext,
    prefetch_execution_context,
    timeout_warnings,
)
from rhesis.backend.jobs.execution.batch.profiling import (
    ResourceSnapshot,
    log_batch_report,
)
from rhesis.backend.jobs.execution.batch.runner import run_batch
from rhesis.backend.jobs.execution.shared import (
    error_test_output,
    is_task_revoked,
    run_deadline,
    run_on_thread_loop,
)

__all__ = ["execute_tests_as_batch", "ExecutionContext"]

logger = logging.getLogger(__name__)


def _persist_failed_results(ctx: "ExecutionContext", results: List[Dict[str, Any]]) -> None:
    """Write error TestResult rows for tests that failed without ever being persisted.

    Called after all recovery rounds complete.  We query the DB first so that
    tests which failed on the invocation path but were later retried and
    persisted by a recovery round don't get a duplicate row.
    """
    from uuid import UUID

    from rhesis.backend.app.database import get_db_with_tenant_variables
    from rhesis.backend.app.models.test_result import TestResult

    failed = [r for r in results if r.get("status") == "failed"]
    if not failed:
        return

    failed_ids = [r["test_id"] for r in failed]

    try:
        with get_db_with_tenant_variables(
            ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
        ) as db:
            existing = {
                str(row.test_id)
                for row in db.query(TestResult.test_id)
                .filter(
                    TestResult.test_run_id == UUID(str(ctx.test_run.id)),
                    TestResult.test_id.in_([UUID(tid) for tid in failed_ids]),
                    TestResult.repeat_index == ctx.repeat_index,
                    TestResult.deleted_at.is_(None),
                )
                .all()
            }
            for result in failed:
                if result["test_id"] not in existing:
                    _persist_error_record(ctx, db, result)
    except Exception as e:
        logger.warning(f"[BATCH] Could not persist error records: {e}")


def _persist_error_record(ctx: "ExecutionContext", db, result: dict) -> None:
    """Write one failed test's error row on *db*; a failed save rolls back only itself."""
    from rhesis.backend.app.services.invokers.common.errors import INTERNAL_ERROR_TYPE
    from rhesis.backend.jobs.execution.batch.persist import persist_result

    tid = result["test_id"]
    snapshot = ctx.test_data_snapshot.get(tid)
    if not snapshot:
        logger.warning(f"[BATCH] Cannot persist error record for {tid}: no snapshot data")
        return

    message = result.get("error", "Execution failed")
    # Mirrors the ErrorResponse shape the primary path stores (``_run_single_turn``
    # persists the invoker dict verbatim), so ``test_output.error`` means the same
    # thing however the row was written: a boolean flag, with the human text in
    # ``output``/``message``. It previously held the message here and a bool there,
    # which left readers guessing at the type.
    #
    # ``output`` matters because the detail views read it: a record setting only
    # ``error`` renders as "No response available".
    error_output = error_test_output(message)
    # ...but only when the target is actually to blame. EndpointService tags its own
    # unexpected exceptions error_type="internal_error", status_code=500; attributing
    # those would have the UI tell the user their endpoint returned HTTP 500 and send
    # them debugging a service that never saw the request.
    if result.get("error_type") and result["error_type"] != INTERNAL_ERROR_TYPE:
        error_output["error_type"] = result["error_type"]
        if result.get("status_code") is not None:
            error_output["status_code"] = result["status_code"]

    try:
        persist_result(
            ctx,
            tid,
            snapshot["test"],
            error_output,
            {},
            [],
            result.get("execution_time", 0),
            False,
            db=db,
        )
        logger.info(
            f"[BATCH] Persisted error record for failed test {tid}: {result.get('error', '')}"
        )
    except Exception as e:
        logger.warning(f"[BATCH] Failed to persist error record for {tid}: {e}")


def _mark_test_run_cancelled(ctx: "ExecutionContext") -> None:
    """Set the test run to Cancelled after the revoke watchdog stopped a batch mid-flight.

    Opens its own session, same as ``_persist_failed_results``: the batch's
    main session was already closed before the async phase started.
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
        logger.warning(f"[BATCH] Could not mark test run {ctx.test_run.id} cancelled: {e}")


def _record_timeout_warnings(
    session: Session, ctx: "ExecutionContext", test_count: int, on_emit=None
) -> None:
    """Tell the user, on the run and in its activity log, when a limit may stop tests early."""
    from rhesis.backend.app import schemas
    from rhesis.backend.app.crud.test_run import update_test_run

    # A warning about the run must never be what stops it.
    try:
        warnings = timeout_warnings(ctx, test_count)
    except Exception as e:
        logger.warning(f"[BATCH] Could not check timeout limits on {ctx.test_run.id}: {e}")
        return
    if not warnings:
        return
    for warning in warnings:
        logger.warning(f"[BATCH] Test run {ctx.test_run.id}: {warning}")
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
        logger.warning(f"[BATCH] Could not record timeout warnings on {ctx.test_run.id}: {e}")


def _run_repeats(
    ctx: "ExecutionContext", test_ids: List[str], repeats: int, on_emit, on_test_phase
) -> List[Dict[str, Any]]:
    """Run every test once per repeat, repeat by repeat, so a stopped run has whole repeats."""
    results: List[Dict[str, Any]] = []
    # A finished test's data is dropped from ctx, so each repeat starts from a copy.
    test_data, input_files = dict(ctx.test_data), dict(ctx.input_files)
    for repeat_index in range(repeats):
        if repeat_index and (ctx.deadline_exceeded or is_task_revoked(ctx.celery_task_id)):
            break
        ctx.test_data, ctx.input_files = dict(test_data), dict(input_files)
        ctx.repeat_index = repeat_index
        ctx.existing_result_ids = ctx.existing_by_repeat.get(repeat_index, set())
        batch = run_on_thread_loop(
            run_batch(ctx, test_ids, on_emit=on_emit, on_test_phase=on_test_phase)
        )
        # Error rows for tests that failed without being persisted (invocation
        # exceptions, timeouts), before results collection counts the rows.
        _persist_failed_results(ctx, batch)
        results.extend({**r, "repeat_index": repeat_index} for r in batch)
    return results


def execute_tests_as_batch(
    session: Session,
    test_config: TestConfiguration,
    test_run: TestRun,
    tests: List[Test],
    reference_test_run_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    on_progress=None,
    on_emit=None,
    on_test_phase=None,
) -> Dict[str, Any]:
    """Three-phase batch execution: pre-fetch, asyncio.gather, trigger results."""
    from rhesis.backend.app.services.test_set import run_repeats
    from rhesis.backend.jobs.execution.shared import (
        create_execution_result,
        trigger_results_collection,
        update_test_run_start,
    )

    start_time = datetime.now(timezone.utc)
    deadline = run_deadline()
    repeats = run_repeats(test_config.attributes)
    total_tests = len(tests) * repeats

    update_test_run_start(
        session,
        test_run,
        ExecutionMode.PARALLEL,
        total_tests,
        start_time,
        batch_mode=True,
    )

    # Phase 1: Pre-fetch all shared data while we still have a DB session.
    ctx = prefetch_execution_context(
        session,
        test_config,
        test_run,
        tests,
        reference_test_run_id=reference_test_run_id,
        trace_id=trace_id,
    )
    # Capture the Celery task ID for cooperative cancellation in the async loop.
    ctx.celery_task_id = (test_run.attributes or {}).get("task_id")
    ctx.deadline = deadline

    # Flush any pending writes (e.g. auth token refresh) and release the DB
    # connection back to the pool.  All needed data lives in ctx (models are
    # expunged).  Without this, the connection sits idle for the entire async
    # phase — potentially 30+ minutes — starving persist_result threads.
    session.commit()
    _record_timeout_warnings(session, ctx, len(ctx.test_data), on_emit)
    session.commit()
    session.close()

    snap_before = ResourceSnapshot.take()
    logger.info(
        f"[BATCH] Starting: {total_tests} tests, "
        f"concurrency={ctx.batch_concurrency}, timeout={ctx.per_test_timeout}s, "
        f"rss={snap_before.peak_rss_mb:.0f}MB"
    )

    # Phase 2: Async execution (DB-free, uses deferred tracing).
    test_ids = [str(t.id) for t in tests if str(t.id) in ctx.test_data]
    results = _run_repeats(ctx, test_ids, repeats, on_emit, on_test_phase)

    succeeded = sum(1 for r in results if r.get("status") == "succeeded")
    failed = sum(1 for r in results if r.get("status") == "failed")
    cancelled = sum(1 for r in results if r.get("status") == "cancelled")
    endpoint_errors = sum(1 for r in results if r.get("status") == "endpoint_error")
    # The only progress write from this side: per-test ticks happen inside
    # persist_result's transaction, and tests that never persisted (skipped,
    # cancelled) never ticked, so this settles the counter at the total.
    if on_progress:
        on_progress(total_tests, total_tests)
    if on_emit and ctx.deadline_exceeded:
        on_emit("Run time limit reached, remaining tests stopped")
    if on_emit:
        parts = [f"{succeeded} succeeded", f"{failed} failed"]
        # Counted separately from both: the test ran and produced a row, but the endpoint
        # rejected the call, so folding it into "succeeded" hides the only fact that
        # matters when an entire run comes back empty.
        if endpoint_errors:
            parts.append(f"{endpoint_errors} rejected by endpoint")
        if cancelled:
            parts.append(f"{cancelled} cancelled")
        on_emit(f"Batch complete: {', '.join(parts)}")

    # Phase 3: Trigger results collection.
    wall_time_ms = (datetime.now(timezone.utc) - start_time).total_seconds() * 1000
    snap_after = ResourceSnapshot.take()

    log_batch_report(
        before=snap_before,
        after=snap_after,
        wall_time_ms=wall_time_ms,
        total_tests=total_tests,
        results=results,
        concurrency=ctx.batch_concurrency,
        test_run_id=str(test_run.id),
    )

    # Skip results collection if the entire run was cancelled or the batch was
    # empty — there are no persisted test results to aggregate and calling
    # collect_results would erroneously overwrite the Cancelled status
    # (total_tests == 0 -> FAILED).
    was_cancelled = bool(results) and all(r.get("status") == "cancelled" for r in results)
    skip_collection = not results or was_cancelled
    if was_cancelled:
        # revoke() without terminate=True never fires task_revoked for a task
        # that had already started (see BaseJob docstring), so nothing else
        # writes the terminal status for a batch stopped mid-flight. Safe to
        # call even if the test-run-cancel endpoint already set this directly.
        _mark_test_run_cancelled(ctx)
    if not skip_collection:
        trigger_results_collection(test_config, str(test_run.id), results)

    return create_execution_result(
        test_run,
        test_config,
        total_tests,
        ExecutionMode.PARALLEL,
        execution_time_total=wall_time_ms,
        batch_mode=True,
        **({"status": "cancelled"} if was_cancelled else {}),
    )
