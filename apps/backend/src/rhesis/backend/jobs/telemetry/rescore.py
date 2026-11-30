"""The production re-score job: judge chosen metrics again on stored traces.

One job row, its progress counted in traces. Traces are judged in batches of
``RESCORE_BATCH_SIZE``, a few at once, each through the same turn and conversation
evaluations as live traces, forced and limited to the chosen metrics. They run here rather
than as queued tasks, so the job ends when the work does.

Each phase judges first and then replaces the metrics' results on its span in one locked
write; the results of phases that didn't judge them again go only once every phase wrote.
So a trace the token limit stops partway keeps its old results wherever nothing new was
written.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from enum import StrEnum
from typing import Any, Callable, Dict, List, Tuple

from psycopg.errors import DeadlockDetected
from sqlalchemy.exc import OperationalError

from rhesis.backend.app.constants import TraceMetricsSection
from rhesis.backend.app.crud.project import find_project
from rhesis.backend.app.crud.telemetry import NotFirstRootError, root_span_rows
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.services.job_deadlines import TRACE_RESCORE_TIME_LIMIT
from rhesis.backend.app.services.telemetry.evaluation_context import build_evaluator
from rhesis.backend.app.services.telemetry.evaluation_results import (
    WrittenPhase,
    remove_stale_results,
    rescore_match,
)
from rhesis.backend.app.services.telemetry.rescore import RESCORE_BATCH_SIZE, RESCORE_CONCURRENCY
from rhesis.backend.app.services.telemetry.trace_metrics_config import trace_metrics_config
from rhesis.backend.app.usage_attribution import with_usage_attribution
from rhesis.backend.app.utils.deadline import Deadline, JobTimeLimitExceeded
from rhesis.backend.celery.core import app
from rhesis.backend.jobs.base import BaseJob
from rhesis.backend.jobs.telemetry.evaluate import (
    evaluate_conversation_trace_metrics,
    evaluate_turn_trace_metrics,
)

logger = logging.getLogger(__name__)

SUCCESS = "success"


class TraceOutcome(StrEnum):
    RESCORED = "rescored"
    FAILED = "failed"
    # Also the status the evaluations return at the token limit.
    QUOTA_EXCEEDED = "quota_exceeded"
    NOT_STARTED = "not_started"


class RescoreCount(StrEnum):
    """Keys of the job's ``job_metadata`` counting traces so far."""

    RESCORED = "rescored"
    FAILED = "failed"


class RescoreStopped(Exception):
    """The re-score stopped before every trace was judged; the message says why."""


def _with_one_retry(step: Callable[[], Any]) -> Any:
    """Run a step, again once if another writer took the spans in the other order or an
    earlier root arrived meanwhile (the evaluation re-raises what it would retry on)."""
    try:
        return step()
    except NotFirstRootError:
        return step()
    except OperationalError as e:
        if not isinstance(e.orig, DeadlockDetected):
            raise
        return step()


def _session(project_id: str, organization_id: str):
    db = SessionLocal()
    bind_scope_to_session(db, organization_id, "", project_id)
    return db


def _quota_left(trace_id: str, project_id: str, organization_id: str) -> bool:
    db = _session(project_id, organization_id)
    try:
        build_evaluator(db, project_id, trace_id, organization_id)
        return True
    except QuotaExceededError:
        return False
    finally:
        db.close()


def _roots(trace_id: str, project_id: str, organization_id: str) -> List[Tuple[str, bool]]:
    """The trace's root spans as ``(row id, has a conversation)``, first root first."""
    db = _session(project_id, organization_id)
    try:
        return [
            (str(root.id), bool(root.conversation_id))
            for root in root_span_rows(db, project_id, trace_id)
        ]
    finally:
        db.close()


def _remove_stale(
    trace_id: str,
    project_id: str,
    organization_id: str,
    metric_ids: List[str],
    written: List[WrittenPhase],
) -> None:
    db = _session(project_id, organization_id)
    try:
        match = rescore_match(db, metric_ids)
        remove_stale_results(db, project_id, trace_id, match, written)
    finally:
        db.close()


def _phase(run: Callable[..., Dict[str, Any]], *args: Any, **kwargs: Any) -> Dict[str, Any]:
    return _with_one_retry(lambda: run(*args, force=True, **kwargs))


def rescore_trace(
    trace_id: str, project_id: str, organization_id: str, metric_ids: List[str]
) -> TraceOutcome:
    """Judge the chosen metrics again on one trace, phase by phase, then drop their results
    from the phases that didn't judge them. Stops at the token limit with the old results
    left wherever nothing new was written."""
    if not _quota_left(trace_id, project_id, organization_id):
        return TraceOutcome.QUOTA_EXCEEDED
    roots = _roots(trace_id, project_id, organization_id)
    context = (trace_id, project_id, organization_id)
    written: List[WrittenPhase] = []
    for root_id, _ in roots:
        out = _phase(
            evaluate_turn_trace_metrics.run, *context, root_span_id=root_id, metric_ids=metric_ids
        )
        if out.get("status") == TraceOutcome.QUOTA_EXCEEDED.value:
            return TraceOutcome.QUOTA_EXCEEDED
        if out.get("status") == SUCCESS:
            written.append((TraceMetricsSection.TURN, out["span_id"]))
    if any(conversation for _, conversation in roots):
        out = _phase(evaluate_conversation_trace_metrics.run, *context, metric_ids=metric_ids)
        if out.get("status") == TraceOutcome.QUOTA_EXCEEDED.value:
            return TraceOutcome.QUOTA_EXCEEDED
        if out.get("status") == SUCCESS:
            written.append((TraceMetricsSection.CONVERSATION, out["span_id"]))
    _with_one_retry(lambda: _remove_stale(*context, metric_ids, written))
    return TraceOutcome.RESCORED


def _judged(trace_id: str, deadline: Deadline, *args: Any) -> TraceOutcome:
    # Checked per trace: a batch can take long enough to outlive the job's own limit.
    if deadline.expired():
        return TraceOutcome.NOT_STARTED
    try:
        return rescore_trace(trace_id, *args)
    except Exception as e:
        logger.error(f"Re-scoring trace {trace_id} failed: {e}", exc_info=True)
        return TraceOutcome.FAILED


def _still_assigned(project_id: str, organization_id: str, metric_ids: List[str]) -> List[str]:
    """The chosen metrics that are still the project's trace metrics."""
    db = _session(project_id, organization_id)
    try:
        project = find_project(db, project_id)
        assigned = {str(i) for i in trace_metrics_config(project).get("metric_ids") or []}
    finally:
        db.close()
    return [i for i in metric_ids if i in assigned]


def _stop_reason(counts: Dict[TraceOutcome, int], total: int) -> str | None:
    rescored = counts[TraceOutcome.RESCORED]
    if counts[TraceOutcome.QUOTA_EXCEEDED]:
        return (
            f"Stopped after {rescored} of {total} traces: the organization reached its "
            "model token limit."
        )
    if counts[TraceOutcome.NOT_STARTED]:
        return f"Stopped after {rescored} of {total} traces: the job reached its time limit."
    return None


@app.task(
    base=BaseJob,
    bind=True,
    display_name="Re-score traces",
    # A retry would judge every trace again, a second bill for the same work.
    autoretry_for=(),
    max_retries=0,
)
def rescore_traces(self, trace_ids: List[str], metric_ids: List[str]) -> Dict[str, Any]:
    """Re-score ``trace_ids`` with the project trace metrics ``metric_ids``."""
    organization_id, _, project_id = self.get_tenant_context()
    kept = _still_assigned(project_id, organization_id, metric_ids)
    if not kept:
        raise RescoreStopped("None of the chosen metrics is a trace metric of this project now.")
    total = len(trace_ids)
    self.set_progress(0, total)
    deadline = Deadline(TRACE_RESCORE_TIME_LIMIT, "Re-scoring traces")
    counts = {outcome: 0 for outcome in TraceOutcome}
    with ThreadPoolExecutor(max_workers=RESCORE_CONCURRENCY) as pool:
        for start in range(0, total, RESCORE_BATCH_SIZE):
            batch = trace_ids[start : start + RESCORE_BATCH_SIZE]
            args = (deadline, project_id, organization_id, kept)
            futures = [
                pool.submit(with_usage_attribution(_judged), trace_id, *args) for trace_id in batch
            ]
            for future in futures:
                counts[future.result()] += 1
                done = counts[TraceOutcome.RESCORED] + counts[TraceOutcome.FAILED]
                self.set_progress(done, total)
            # Progress counts both; the dialog shows them apart.
            self.merge_job_metadata(
                {
                    RescoreCount.RESCORED.value: counts[TraceOutcome.RESCORED],
                    RescoreCount.FAILED.value: counts[TraceOutcome.FAILED],
                }
            )
            reason = _stop_reason(counts, total)
            if reason and counts[TraceOutcome.NOT_STARTED]:
                raise JobTimeLimitExceeded(reason)
            if reason:
                raise RescoreStopped(reason)
    if counts[TraceOutcome.FAILED] and not counts[TraceOutcome.RESCORED]:
        raise RescoreStopped(f"Re-scoring failed on all {total} traces.")
    return {
        "status": SUCCESS,
        "traces": total,
        "rescored": counts[TraceOutcome.RESCORED],
        "failed": counts[TraceOutcome.FAILED],
        "dropped_metrics": [i for i in metric_ids if i not in kept],
    }
