"""Writing a play: its spans, its test result and its progress tick in one commit, then the
signal that its conversation is done."""

import logging
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test
from rhesis.backend.jobs.execution.conversation import signal_conversation_done
from rhesis.backend.jobs.execution.engine.context import ExecutionContext
from rhesis.backend.jobs.tracking import tick_progress
from rhesis.sdk.spec import TestOutput

if TYPE_CHECKING:
    from rhesis.backend.jobs.execution.engine.play import Play

logger = logging.getLogger(__name__)


def persist_result(
    ctx: ExecutionContext,
    play: "Play",
    test: Test,
    output: TestOutput,
    metrics_results: Dict[str, Any],
    deferred_traces: list,
    output_files: Sequence[Dict[str, Any]] = (),
    db: Optional[Session] = None,
) -> None:
    """Write deferred traces, write test result, tick progress, commit.

    On *db* when given (the run's result writer shares one session across tests),
    else on a session of its own.

    The progress tick rides in the result's transaction on purpose: it is only true once the
    row is there. A failed persist means no tick, and the run's final
    ``on_progress(total, total)`` settles the count.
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
        _write(s, ctx, play, test, output, metrics_results, deferred_traces, list(output_files))


def _write(
    db: Session,
    ctx: ExecutionContext,
    play: "Play",
    test: Test,
    output: TestOutput,
    metrics_results: Dict[str, Any],
    deferred_traces: list,
    output_files: List[Dict[str, Any]],
) -> None:
    from rhesis.backend.app.services.invokers.tracing import persist_deferred_traces
    from rhesis.backend.jobs.execution.executors.results import create_test_result_record

    left_out_before = set(ctx.left_out_known)
    try:
        # Not committed alone: a result that fails to save must not leave its spans behind.
        persist_deferred_traces(db, deferred_traces, commit=False)

        create_test_result_record(
            db=db,
            test=test,
            test_run_id=str(ctx.test_run.id),
            test_id=play.test_id,
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
            metrics_results=metrics_results,
            output=output,
            output_files=output_files,
            repeat_index=play.repeat_index,
            planned=ctx.planned_metrics,
            left_out_known=ctx.left_out_known,
        )
        tick_progress(db, ctx.celery_task_id)

        db.commit()

        if deferred_traces:
            signal_conversation_done(
                db, output, deferred_traces[0].trace_id, ctx.project_id, ctx.organization_id
            )
    except Exception:
        db.rollback()
        # What this play recorded was rolled back with it.
        ctx.left_out_known.intersection_update(left_out_before)
        raise
