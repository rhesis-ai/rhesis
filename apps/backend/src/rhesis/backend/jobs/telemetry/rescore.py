"""The production re-score job: judge chosen metrics again on stored traces.

One job row, its progress counted in traces. Traces are judged in batches of
``RESCORE_BATCH_SIZE``, a few at once, each through the same turn and conversation
evaluations as live traces, forced and limited to the chosen metrics. They run here rather
than as queued tasks, so the job ends when the work does. At the token limit the job stops
and says so.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from enum import StrEnum
from typing import Any, Callable, Dict, List

from psycopg.errors import DeadlockDetected
from sqlalchemy.exc import OperationalError

from rhesis.backend.app.crud.telemetry import NotFirstRootError
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.services.job_deadlines import TRACE_RESCORE_TIME_LIMIT
from rhesis.backend.app.services.telemetry.evaluation_context import build_evaluator
from rhesis.backend.app.services.telemetry.evaluation_results import clear_metric_results
from rhesis.backend.app.services.telemetry.rescore import RESCORE_BATCH_SIZE, RESCORE_CONCURRENCY
from rhesis.backend.app.usage_attribution import with_usage_attribution
from rhesis.backend.app.utils.deadline import Deadline
from rhesis.backend.celery.core import app
from rhesis.backend.jobs.base import BaseJob
from rhesis.backend.jobs.telemetry.evaluate import (
    evaluate_conversation_trace_metrics,
    evaluate_turn_trace_metrics,
)

logger = logging.getLogger(__name__)


class TraceOutcome(StrEnum):
    RESCORED = "rescored"
    FAILED = "failed"
    # Also the status the evaluations return at the token limit.
    QUOTA_EXCEEDED = "quota_exceeded"


class RescoreStopped(Exception):
    """The re-score stopped before every trace was judged; the message says why."""


def _with_one_retry(phase: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    """Run a phase, again once if another writer took the spans in the other order or an
    earlier root arrived meanwhile (the evaluation re-raises what it would retry on)."""
    try:
        return phase()
    except NotFirstRootError:
        return phase()
    except OperationalError as e:
        if not isinstance(e.orig, DeadlockDetected):
            raise
        return phase()


def _quota_left(trace_id: str, project_id: str, organization_id: str) -> bool:
    db = SessionLocal()
    try:
        bind_scope_to_session(db, organization_id, "", project_id)
        build_evaluator(db, project_id, trace_id, organization_id)
        return True
    except QuotaExceededError:
        return False
    finally:
        db.close()


def _clear(trace_id: str, project_id: str, organization_id: str, names: List[str]) -> List[Any]:
    db = SessionLocal()
    try:
        bind_scope_to_session(db, organization_id, "", project_id)
        return [
            (str(root.id), bool(root.conversation_id))
            for root in clear_metric_results(db, project_id, trace_id, names)
        ]
    finally:
        db.close()


def rescore_trace(
    trace_id: str,
    project_id: str,
    organization_id: str,
    metric_ids: List[str],
    metric_names: List[str],
) -> TraceOutcome:
    """Judge the chosen metrics again on one trace: their results go from every phase, then
    each turn and the conversation are judged again and merged in."""
    # Checked before anything is removed, so a trace isn't left without its results.
    if not _quota_left(trace_id, project_id, organization_id):
        return TraceOutcome.QUOTA_EXCEEDED
    roots = _clear(trace_id, project_id, organization_id, metric_names)
    outcomes = []
    for root_id, _ in roots:
        outcomes.append(
            _with_one_retry(
                lambda root_id=root_id: evaluate_turn_trace_metrics.run(
                    trace_id,
                    project_id,
                    organization_id,
                    root_span_id=root_id,
                    force=True,
                    metric_ids=metric_ids,
                )
            )
        )
    if any(conversation for _, conversation in roots):
        outcomes.append(
            _with_one_retry(
                lambda: evaluate_conversation_trace_metrics.run(
                    trace_id, project_id, organization_id, force=True, metric_ids=metric_ids
                )
            )
        )
    if any(out.get("status") == TraceOutcome.QUOTA_EXCEEDED.value for out in outcomes):
        return TraceOutcome.QUOTA_EXCEEDED
    return TraceOutcome.RESCORED


def _judged(trace_id: str, *args: Any) -> TraceOutcome:
    try:
        return rescore_trace(trace_id, *args)
    except Exception as e:
        logger.error(f"Re-scoring trace {trace_id} failed: {e}", exc_info=True)
        return TraceOutcome.FAILED


@app.task(
    base=BaseJob,
    bind=True,
    display_name="Re-score traces",
    # A retry would judge every trace again, a second bill for the same work.
    autoretry_for=(),
    max_retries=0,
)
def rescore_traces(
    self, trace_ids: List[str], metric_ids: List[str], metric_names: List[str]
) -> Dict[str, Any]:
    """Re-score ``trace_ids`` with the metrics ``metric_ids`` (named ``metric_names``)."""
    organization_id, _, project_id = self.get_tenant_context()
    total = len(trace_ids)
    self.set_progress(0, total)
    deadline = Deadline(TRACE_RESCORE_TIME_LIMIT, "Re-scoring traces")
    counts = {outcome: 0 for outcome in TraceOutcome}
    with ThreadPoolExecutor(max_workers=RESCORE_CONCURRENCY) as pool:
        for start in range(0, total, RESCORE_BATCH_SIZE):
            deadline.check()
            batch = trace_ids[start : start + RESCORE_BATCH_SIZE]
            args = (project_id, organization_id, metric_ids, metric_names)
            futures = [
                pool.submit(with_usage_attribution(_judged), trace_id, *args) for trace_id in batch
            ]
            for future in futures:
                outcome = future.result()
                counts[outcome] += 1
                if outcome is not TraceOutcome.QUOTA_EXCEEDED:
                    done = counts[TraceOutcome.RESCORED] + counts[TraceOutcome.FAILED]
                    self.set_progress(done, total)
            if counts[TraceOutcome.QUOTA_EXCEEDED]:
                raise RescoreStopped(
                    f"Stopped after {counts[TraceOutcome.RESCORED]} of {total} traces: the "
                    "organization reached its model token limit."
                )
    return {
        "status": "success",
        "traces": total,
        "rescored": counts[TraceOutcome.RESCORED],
        "failed": counts[TraceOutcome.FAILED],
    }
