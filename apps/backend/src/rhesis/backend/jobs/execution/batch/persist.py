"""
Synchronous DB persistence for batch test results.

Writes deferred traces, creates the test-result record, ticks the job's progress
counter in the same transaction, and signals conversation completion for
multi-turn tests. Runs on the result writer's shared session, or a session of its own.
"""

import copy
import logging
from contextlib import nullcontext
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test
from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.tracking import tick_progress

logger = logging.getLogger(__name__)


def persist_result(
    ctx: ExecutionContext,
    test_id: str,
    test: Test,
    output: Dict[str, Any],
    metrics_results: Dict[str, Any],
    deferred_traces: list,
    execution_time: float,
    is_multi_turn: bool,
    db: Optional[Session] = None,
) -> None:
    """Write deferred traces, write test result, tick progress, commit.

    On *db* when given (the run's result writer shares one session across tests),
    else on a session of its own.

    The progress tick rides in the result's transaction on purpose: it used to
    be a separate ``set_progress`` call per test, each on its own session, and
    it is only true once the row is there. A failed persist means no tick,
    and the batch's final ``on_progress(total, total)`` settles the count.
    """
    from rhesis.backend.app.database import get_db_with_tenant_variables

    session = (
        nullcontext(db)
        if db is not None
        else get_db_with_tenant_variables(
            ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
        )
    )
    with session as s:
        _write(
            s,
            ctx,
            test_id,
            test,
            output,
            metrics_results,
            deferred_traces,
            execution_time,
            is_multi_turn,
        )


def _write(
    db: Session,
    ctx: ExecutionContext,
    test_id: str,
    test: Test,
    output: Dict[str, Any],
    metrics_results: Dict[str, Any],
    deferred_traces: list,
    execution_time: float,
    is_multi_turn: bool,
) -> None:
    from rhesis.backend.app.services.invokers.tracing import persist_deferred_traces
    from rhesis.backend.jobs.execution.executors.results import create_test_result_record

    try:
        if deferred_traces:
            persist_deferred_traces(db, deferred_traces)

        metadata = None
        if ctx.reference_test_run_id:
            metadata = {
                "source": "rescore",
                "reference_test_run_id": ctx.reference_test_run_id,
            }

        create_test_result_record(
            db=db,
            test=test,
            test_config_id=str(ctx.test_config.id),
            test_run_id=str(ctx.test_run.id),
            test_id=test_id,
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
            execution_time=execution_time,
            metrics_results=metrics_results,
            # Copied: saving moves files out of it, and a failed save is tried again.
            processed_result=copy.deepcopy(output),
            metadata=metadata,
            trial_index=ctx.trial_index,
        )
        tick_progress(db, ctx.celery_task_id)

        db.commit()

        if is_multi_turn and deferred_traces:
            signal_conversation_complete_for(ctx, deferred_traces)
    except Exception:
        db.rollback()
        raise


def persist_unsaved_traces(ctx: ExecutionContext) -> None:
    """Write the traces of tests that were stopped: by a time limit, a crash or a cancel."""
    from rhesis.backend.app.database import get_db_with_tenant_variables
    from rhesis.backend.app.services.invokers.tracing import persist_deferred_traces

    stopped = {test_id: traces for test_id, traces in ctx.unsaved_traces.items() if traces}
    ctx.unsaved_traces.clear()
    if not stopped:
        return
    try:
        with get_db_with_tenant_variables(
            ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
        ) as db:
            for test_id, traces in stopped.items():
                try:
                    persist_deferred_traces(db, traces)
                    db.commit()
                except Exception as e:
                    db.rollback()
                    logger.warning(f"[BATCH] Could not save the traces of test {test_id}: {e}")
    except Exception as e:
        logger.warning(f"[BATCH] Could not save the traces of stopped tests: {e}")


def signal_conversation_complete_for(ctx: ExecutionContext, deferred_traces: list) -> None:
    """Notify the trace-metrics cache that a conversation is done."""
    try:
        trace_id = deferred_traces[0].trace_id
        project_id = str(ctx.endpoint.project_id) if ctx.endpoint.project_id else None

        if trace_id and project_id:
            from rhesis.backend.app.services.telemetry.trace_metrics_cache import (
                signal_conversation_complete,
            )

            signal_conversation_complete(trace_id, project_id, ctx.organization_id)
            logger.info(f"[BATCH] Signaled conversation complete for trace {trace_id}")
    except Exception as e:
        logger.warning(f"[BATCH] Failed to signal conversation complete: {e}")
