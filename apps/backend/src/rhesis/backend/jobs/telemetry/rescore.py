"""The production re-score job: judge chosen metrics again on stored traces.

One job row, its progress counted in traces. ``RESCORE_CONCURRENCY`` traces are open at
once and the next starts as soon as one lands, each through the same turn and conversation
evaluations as live traces, forced and limited to the chosen metrics. A trace's turns are
judged together too, on a pool of their own shared by the whole job, so one long
conversation no longer holds a trace open for turn after turn. They run here rather than
as queued tasks, so the job ends when the work does.

Each phase judges first and then replaces the metrics' results on its span in one locked
write; the results of phases that didn't judge them again go only once every phase wrote.
So a trace the token limit stops partway keeps its old results wherever nothing new was
written.
"""

import logging
from concurrent.futures import FIRST_COMPLETED, Executor, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import islice
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from psycopg.errors import DeadlockDetected
from sqlalchemy.exc import OperationalError

from rhesis.backend.app.constants import TraceMetricsSection
from rhesis.backend.app.crud.metric import get_metrics_by_ids
from rhesis.backend.app.crud.telemetry import NotFirstRootError, root_span_rows
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.schemas.rescore_metadata import (
    RescoreMetadata,
    RescoreMetricCount,
    RescoreVerdict,
)
from rhesis.backend.app.services.job_deadlines import TRACE_RESCORE_TIME_LIMIT
from rhesis.backend.app.services.telemetry.evaluation_context import build_evaluator
from rhesis.backend.app.services.telemetry.evaluation_results import (
    WrittenPhase,
    remove_stale_results,
    rescore_match,
)
from rhesis.backend.app.services.telemetry.rescore import (
    RESCORE_CONCURRENCY,
    RESCORE_IN_FLIGHT,
    RESCORE_REPORT_EVERY,
    RESCORE_TURN_CONCURRENCY,
)
from rhesis.backend.app.usage_attribution import with_usage_attribution
from rhesis.backend.app.utils.deadline import Deadline, JobTimeLimitExceeded
from rhesis.backend.celery.core import app
from rhesis.backend.jobs.base import BaseJob
from rhesis.backend.jobs.execution.shared import is_task_revoked
from rhesis.backend.jobs.telemetry.evaluate import (
    evaluate_conversation_trace_metrics,
    evaluate_turn_trace_metrics,
)

logger = logging.getLogger(__name__)

SUCCESS = "success"
#: Returned when the person asked the job to stop. BaseJob reads it and marks the job
#: cancelled rather than failed.
CANCELLED = "cancelled"

#: Which result a trace shows when a metric's units differ: the highest. A unit it could judge
#: outranks one it could not, and not applicable stands only when every unit was.
_VERDICT_RANK = {
    RescoreVerdict.NOT_APPLICABLE: 0,
    RescoreVerdict.INCONCLUSIVE: 1,
    RescoreVerdict.ERROR: 2,
    RescoreVerdict.PASSED: 3,
    RescoreVerdict.FAILED: 4,
}


class TraceOutcome(StrEnum):
    RESCORED = "rescored"
    FAILED = "failed"
    # Also the status the evaluations return at the token limit.
    QUOTA_EXCEEDED = "quota_exceeded"
    NOT_STARTED = "not_started"


@dataclass
class Tally:
    """What the job has judged so far: traces by outcome, and each metric's results."""

    counts: Dict[TraceOutcome, int] = field(
        default_factory=lambda: {outcome: 0 for outcome in TraceOutcome}
    )
    metrics: Dict[str, RescoreMetricCount] = field(default_factory=dict)

    def add(self, outcome: TraceOutcome, verdicts: Dict[str, RescoreVerdict]) -> None:
        self.counts[outcome] += 1
        for name, verdict in verdicts.items():
            if verdict is RescoreVerdict.INCONCLUSIVE:
                continue
            row = self.metrics.setdefault(name, RescoreMetricCount())
            setattr(row, verdict.value, getattr(row, verdict.value) + 1)

    @property
    def done(self) -> int:
        """Traces the job has finished with, judged or failed."""
        return self.counts[TraceOutcome.RESCORED] + self.counts[TraceOutcome.FAILED]

    def metadata(self) -> Dict[str, Any]:
        """The counts as the job row stores them. Only the keys this job owns are sent,
        so ``traces`` and ``metrics``, written when it was queued, are left alone."""
        return RescoreMetadata(
            rescored=self.counts[TraceOutcome.RESCORED],
            failed=self.counts[TraceOutcome.FAILED],
            metric_counts=self.metrics,
        ).model_dump(mode="json", include={"rescored", "failed", "metric_counts"})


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


def _merge_verdicts(into: Dict[str, RescoreVerdict], phase: Dict[str, Any]) -> None:
    """Fold one phase's verdicts in. A metric fails the trace if it failed any unit it judged."""
    for name, verdict in (phase.get("verdicts") or {}).items():
        into[name] = max(into.get(name, verdict), verdict, key=_VERDICT_RANK.__getitem__)


def _judged_turns(
    turns: Optional[Executor],
    root_ids: List[str],
    context: Tuple[str, str, str],
    metric_ids: List[str],
) -> List[Dict[str, Any]]:
    """Every turn of one trace, judged on ``turns`` when the job lends it a pool.

    A long conversation used to judge its turns one after another while holding a trace
    slot, so the rest of the job waited on its slowest trace. Without a pool (a direct
    call) the turns run in order, as they always did.
    """

    def judge(root_id: str) -> Dict[str, Any]:
        return _phase(
            evaluate_turn_trace_metrics.run, *context, root_span_id=root_id, metric_ids=metric_ids
        )

    if turns is None:
        return [judge(root_id) for root_id in root_ids]
    # Wrapped again: the pool's threads are not the ones the trace was attributed on.
    submitted = [turns.submit(with_usage_attribution(judge), root_id) for root_id in root_ids]
    try:
        return [future.result() for future in submitted]
    except Exception:
        # The trace has failed either way; drop the turns that have not started rather
        # than pay a judge call for each of them. One already running still finishes.
        for future in submitted:
            future.cancel()
        raise


def rescore_trace(
    trace_id: str,
    project_id: str,
    organization_id: str,
    metric_ids: List[str],
    turns: Optional[Executor] = None,
) -> Tuple[TraceOutcome, Dict[str, RescoreVerdict]]:
    """Judge the chosen metrics again on one trace, phase by phase, then drop their results
    from the phases that didn't judge them. Stops at the token limit with the old results
    left wherever nothing new was written. Returns the outcome and each metric's verdict
    for the trace."""
    verdicts: Dict[str, RescoreVerdict] = {}
    if not _quota_left(trace_id, project_id, organization_id):
        return TraceOutcome.QUOTA_EXCEEDED, verdicts
    roots = _roots(trace_id, project_id, organization_id)
    context = (trace_id, project_id, organization_id)
    written: List[WrittenPhase] = []
    judged = _judged_turns(turns, [root_id for root_id, _ in roots], context, metric_ids)
    for out in judged:
        if out.get("status") == SUCCESS:
            written.append((TraceMetricsSection.TURN, out["span_id"]))
            _merge_verdicts(verdicts, out)
    # Counted after every turn, since turns judged together all land before this.
    if any(out.get("status") == TraceOutcome.QUOTA_EXCEEDED.value for out in judged):
        return TraceOutcome.QUOTA_EXCEEDED, verdicts
    if any(conversation for _, conversation in roots):
        out = _phase(evaluate_conversation_trace_metrics.run, *context, metric_ids=metric_ids)
        if out.get("status") == TraceOutcome.QUOTA_EXCEEDED.value:
            return TraceOutcome.QUOTA_EXCEEDED, verdicts
        if out.get("status") == SUCCESS:
            written.append((TraceMetricsSection.CONVERSATION, out["span_id"]))
            _merge_verdicts(verdicts, out)
    _with_one_retry(lambda: _remove_stale(*context, metric_ids, written))
    return TraceOutcome.RESCORED, verdicts


def _judged(
    trace_id: str, deadline: Deadline, *args: Any
) -> Tuple[TraceOutcome, Dict[str, RescoreVerdict]]:
    # Checked per trace: the queue can take long enough to outlive the job's own limit.
    if deadline.expired():
        return TraceOutcome.NOT_STARTED, {}
    try:
        return rescore_trace(trace_id, *args)
    except Exception as e:
        logger.error(f"Re-scoring trace {trace_id} failed: {e}", exc_info=True)
        return TraceOutcome.FAILED, {}


def _still_there(project_id: str, organization_id: str, metric_ids: List[str]) -> List[str]:
    """The chosen metrics that still exist; one deleted between queueing and running is dropped."""
    db = _session(project_id, organization_id)
    try:
        found = {str(m.id) for m in get_metrics_by_ids(db, organization_id, metric_ids)}
    finally:
        db.close()
    return [i for i in metric_ids if i in found]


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


def _as_judged(
    pool: Executor,
    trace_ids: List[str],
    args: Tuple[Any, ...],
    stopping: Callable[[], bool],
) -> Iterator[Tuple[TraceOutcome, Dict[str, RescoreVerdict]]]:
    """Judge every trace, yielding each result the moment it lands rather than in the order
    the traces were submitted.

    ``RESCORE_IN_FLIGHT`` traces are submitted at a time and one more goes in as each
    finishes, so the pool keeps judging while traces remain. Waiting for a whole batch
    instead would leave workers idle behind its slowest trace, and reading the futures in
    order would hold progress back behind a slow trace that later ones have already passed.

    Once ``stopping`` says so, no further trace is submitted. The ones already under way
    still finish, since a judged trace cannot be half written.
    """
    feed = iter(trace_ids)

    def submit(trace_id: str) -> Future:
        return pool.submit(with_usage_attribution(_judged), trace_id, *args)

    pending: Set[Future] = {submit(trace_id) for trace_id in islice(feed, RESCORE_IN_FLIGHT)}
    while pending:
        landed, pending = wait(pending, return_when=FIRST_COMPLETED)
        for future in landed:
            yield future.result()
        wanted = 0 if stopping() else len(landed)
        pending |= {submit(trace_id) for trace_id in islice(feed, wanted)}


def _stop(reason: str, counts: Dict[TraceOutcome, int]) -> Exception:
    """The error that ends a re-score early, as the job's own time limit or as a stop."""
    if counts[TraceOutcome.NOT_STARTED]:
        return JobTimeLimitExceeded(reason)
    return RescoreStopped(reason)


@app.task(
    base=BaseJob,
    bind=True,
    display_name="Re-score traces",
    # A retry would judge every trace again, a second bill for the same work.
    autoretry_for=(),
    max_retries=0,
)
def rescore_traces(self, trace_ids: List[str], metric_ids: List[str]) -> Dict[str, Any]:
    """Re-score ``trace_ids`` with the metrics ``metric_ids``."""
    organization_id, _, project_id = self.get_tenant_context()
    kept = _still_there(project_id, organization_id, metric_ids)
    if not kept:
        raise RescoreStopped("None of the chosen metrics exists any more.")
    total = len(trace_ids)
    self.set_progress(0, total)
    deadline = Deadline(TRACE_RESCORE_TIME_LIMIT, "Re-scoring traces")
    tally = Tally()
    # Cancelling is cooperative: the cancel endpoint revokes the task and moves the row to
    # cancelling, and a running job is expected to notice. Checked as each trace lands,
    # which is the only point this loop is not inside a judge call.
    task_id = getattr(self.request, "id", None)

    def stopping() -> bool:
        return is_task_revoked(task_id)

    cancelled = False
    with ExitStack() as pools:
        # Two pools, never one: a trace waits on its own turns, and a thread waiting for
        # work queued behind it in the same pool would wait for ever. The traces pool is
        # entered second so it is closed first, leaving the turns it waits on open.
        turns = pools.enter_context(ThreadPoolExecutor(max_workers=RESCORE_TURN_CONCURRENCY))
        pool = pools.enter_context(ThreadPoolExecutor(max_workers=RESCORE_CONCURRENCY))
        args = (deadline, project_id, organization_id, kept, turns)
        for outcome, verdicts in _as_judged(pool, trace_ids, args, stopping):
            tally.add(outcome, verdicts)
            # Progress counts judged and failed together; the drawer shows them apart.
            self.set_progress(tally.done, total)
            if tally.done % RESCORE_REPORT_EVERY == 0:
                self.merge_job_metadata(tally.metadata())
            if stopping():
                cancelled = True
                break
            reason = _stop_reason(tally.counts, total)
            if reason:
                self.merge_job_metadata(tally.metadata())
                raise _stop(reason, tally.counts)
    self.merge_job_metadata(tally.metadata())
    if cancelled:
        return {
            "status": CANCELLED,
            "traces": total,
            "rescored": tally.counts[TraceOutcome.RESCORED],
            "failed": tally.counts[TraceOutcome.FAILED],
        }
    if tally.counts[TraceOutcome.FAILED] and not tally.counts[TraceOutcome.RESCORED]:
        raise RescoreStopped(f"Re-scoring failed on all {total} traces.")
    return {
        "status": SUCCESS,
        "traces": total,
        "rescored": tally.counts[TraceOutcome.RESCORED],
        "failed": tally.counts[TraceOutcome.FAILED],
        "dropped_metrics": [i for i in metric_ids if i not in kept],
    }
