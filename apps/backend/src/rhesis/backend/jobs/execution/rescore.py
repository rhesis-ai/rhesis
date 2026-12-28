"""A re-score run: judge stored traces again, without calling the endpoint.

A test run's re-score judges each of its results on its trace, as the test read when it ran
(``test_result.test_spec``), and stores a result of its own pointing at the same trace. A
production window's judges each trace with the metrics it picked, phase by phase as live
scoring does, into rows of its own. The old results stay either way, and a reviewer's
override of the same metric is carried onto the new row.

A few traces are judged at once, and a production trace's turns together. A test run's
results are read once up front; each new result is written in a session of its own.
"""

import logging
import threading
import time
from collections import Counter
from concurrent.futures import Executor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from functools import partial
from typing import Any, Callable, Dict, List, Optional, Tuple

from psycopg.errors import DeadlockDetected
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric import get_metrics_by_ids
from rhesis.backend.app.crud.metric_result import overrides_on_result, overrides_on_trace
from rhesis.backend.app.crud.telemetry import (
    NotFirstRootError,
    root_span_rows,
    trace_ids_of_test_results,
)
from rhesis.backend.app.crud.test_result import newest_result_ids
from rhesis.backend.app.crud.test_run import get_test_run
from rhesis.backend.app.database import bind_scope_to_session, get_db_with_tenant_variables
from rhesis.backend.app.schemas.rescore_metadata import (
    RescoreMetadata,
    RescoreMetricCount,
    RescoreVerdict,
)
from rhesis.backend.app.services.connector.metric_sender import connector_metric_sender
from rhesis.backend.app.services.evaluation_settings import resolve_project_evaluation_timeout
from rhesis.backend.app.services.metric_results import carry_overrides, owning_session
from rhesis.backend.app.services.metric_scope import MetricScopes
from rhesis.backend.app.services.rescore import Rescore
from rhesis.backend.app.services.run_config import RunConfigKey, run_config_of
from rhesis.backend.app.services.run_models import resolve_run_models
from rhesis.backend.app.services.test_output import stored_output
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.app.usage_attribution import with_usage_attribution
from rhesis.backend.jobs.enums import ExecutionMode, RunStatus
from rhesis.backend.jobs.execution.engine.context import (
    finished_plays,
    resolve_metric_judge_models,
)
from rhesis.backend.jobs.execution.evaluation import NotJudged, judge_test
from rhesis.backend.jobs.execution.executors.results import create_test_result_record
from rhesis.backend.jobs.execution.run import TestExecutionError, update_test_run_status
from rhesis.backend.jobs.execution.shared import (
    create_execution_result,
    is_task_revoked,
    run_deadline,
    run_on_thread_loop,
    trigger_results_collection,
    update_test_run_start,
)
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.sdk.spec import ErrorKind, RunError, TestOutput, TestSpec

logger = logging.getLogger(__name__)

#: Traces judged at once.
RESCORE_CONCURRENCY = 5
#: Production turns judged at once across the run, whichever traces they belong to.
RESCORE_TURN_CONCURRENCY = RESCORE_CONCURRENCY
#: Traces between writes of a production re-score's per-metric counts, which the drawer polls.
RESCORE_REPORT_EVERY = 10

#: Which result a trace shows when a metric's units differ: the highest.
_VERDICT_RANK = {
    RescoreVerdict.NOT_APPLICABLE: 0,
    RescoreVerdict.INCONCLUSIVE: 1,
    RescoreVerdict.ERROR: 2,
    RescoreVerdict.PASSED: 3,
    RescoreVerdict.FAILED: 4,
}
Verdicts = Dict[str, RescoreVerdict]


class Outcome(StrEnum):
    JUDGED = "judged"
    FAILED = "failed"
    # Also the status a production evaluation returns at the token limit.
    QUOTA_EXCEEDED = "quota_exceeded"
    NOT_STARTED = "not_started"


class _Report:
    """A production re-score's counts, stored on its job row as the traces land."""

    def __init__(self, write: Optional[Callable[[Dict[str, Any]], None]]):
        self._write = write
        self._stored = RescoreMetadata()

    def start(self, traces: int, metrics: List[str]) -> None:
        self._stored.traces, self._stored.metrics = traces, metrics
        self.write()

    def add(self, outcome: Outcome, verdicts: Verdicts) -> None:
        if outcome is Outcome.JUDGED:
            self._stored.rescored += 1
        elif outcome is Outcome.FAILED:
            self._stored.failed += 1
        for name, verdict in verdicts.items():
            count = self._stored.metric_counts.setdefault(name, RescoreMetricCount())
            setattr(count, verdict.value, getattr(count, verdict.value) + 1)
        if (self._stored.rescored + self._stored.failed) % RESCORE_REPORT_EVERY == 0:
            self.write()

    def write(self) -> None:
        if self._write:
            self._write(self._stored.model_dump(mode="json"))


@dataclass(frozen=True)
class _Run:
    """What every trace of one re-score shares: plain values, read from any thread."""

    test_run_id: str
    organization_id: str
    user_id: str
    project_id: str
    deadline: float
    celery_task_id: Optional[str]
    evaluation_model: Any = None
    #: A window re-score's picked judge, by id; the project's judge when None.
    evaluation_model_id: Optional[str] = None
    #: Set once a trace hits the token limit, so the rest don't start.
    out_of_tokens: threading.Event = field(default_factory=threading.Event)

    def session(self):
        return get_db_with_tenant_variables(self.organization_id, self.user_id, self.project_id)

    def stopped(self) -> bool:
        return (
            self.out_of_tokens.is_set()
            or time.monotonic() >= self.deadline
            or is_task_revoked(self.celery_task_id)
        )


def as_run(db: Session, result: models.TestResult) -> Optional[models.Test]:
    """The test as ``result`` ran: its stored spec, with the live test's requirement, metadata
    and prompt, which the spec doesn't hold. The live test when the result stored no spec;
    None when neither is left. Never added to the session."""
    live = db.get(models.Test, result.test_id) if result.test_id else None
    try:
        spec = TestSpec.model_validate(result.test_spec) if result.test_spec else None
    except ValidationError:
        logger.warning(f"Result {result.id} stored a test spec that no longer reads; live test")
        spec = None
    if spec is None:
        return live
    return models.Test(
        id=result.test_id,
        organization_id=result.organization_id,
        project_id=getattr(live, "project_id", None),
        requirement_id=getattr(live, "requirement_id", None),
        test_metadata=getattr(live, "test_metadata", None),
        **spec_columns(spec),
    )


def _earlier_overrides(db: Session, result_id: Any, trace_id: Optional[str]):
    if trace_id:
        return overrides_on_trace(db, trace_id)
    return overrides_on_result(db, result_id)


def _judging_failed(source: "_Source") -> Callable[[Exception], None]:
    def _record(error: Exception) -> None:
        # A stale or unusable contract says why itself.
        message = (
            str(error) if isinstance(error, NotJudged) else f"Judging it again failed: {error}"
        )
        error = RunError(kind=ErrorKind.JUDGING, message=message)
        source.output = source.output.model_copy(update={"error": error})

    return _record


@dataclass
class _Source:
    """One stored result to judge again, as plain values a worker thread can read."""

    test_id: str
    repeat_index: int
    test: Optional[models.Test]
    output: Optional[TestOutput]
    trace_id: Optional[str]
    configs: List[Any]


@dataclass
class _Judging:
    """What judging a run's results needs, read once in the run's session."""

    sources: Dict[Any, _Source]
    finished: set
    evaluator_options: Dict[str, Any]
    _local: threading.local = field(default_factory=threading.local)

    def evaluator(self) -> MetricEvaluator:
        """One per worker thread: each judges on its own event loop."""
        if not hasattr(self._local, "evaluator"):
            self._local.evaluator = MetricEvaluator(**self.evaluator_options)
        return self._local.evaluator


def _sources(
    db: Session, run: _Run, test_run: models.TestRun, result_ids: List[Any]
) -> Dict[Any, _Source]:
    """Each result's test as it ran, output, trace and metric configs, in a few queries."""
    results = db.query(models.TestResult).filter(models.TestResult.id.in_(result_ids)).all()
    # Warms the session, so as_run finds each live test without a query of its own.
    test_ids = {r.test_id for r in results if r.test_id}
    db.query(models.Test).filter(models.Test.id.in_(test_ids)).all()
    trace_ids = trace_ids_of_test_results(db, [r.id for r in results])
    tests = {r.id: as_run(db, r) for r in results}
    scopes = MetricScopes(db, run.organization_id, run.user_id, test_run.test_set, test_run)
    try:
        scopes.load_requirement_metrics([t for t in tests.values() if t is not None])
        scopes.load_attached_metrics([t for t in tests.values() if t is not None])
        configs = {i: scopes.configs(t) if t is not None else [] for i, t in tests.items()}
    finally:
        # Resolving a test's metrics binds its project; the run's scope stays bound.
        bind_scope_to_session(db, run.organization_id, run.user_id, run.project_id)
    sources = {}
    for result in results:
        output = _judged_again(stored_output(result.test_output))
        trace_id = trace_ids.get(result.id)
        if output is not None and trace_id and not output.trace_id:
            # So the judges read the stored trace.
            output = output.model_copy(update={"trace_id": trace_id})
        sources[result.id] = _Source(
            str(result.test_id),
            result.repeat_index,
            tests[result.id],
            output,
            trace_id,
            configs[result.id],
        )
    for test in tests.values():
        if test is not None and owning_session(test) is db:
            db.expunge(test)
    return sources


def _judged_again(output: Optional[TestOutput]) -> Optional[TestOutput]:
    """An output whose judging failed is judged again; any other error stays."""
    if output is None or output.error is None or output.error.kind != ErrorKind.JUDGING:
        return output
    return output.model_copy(update={"error": None})


def _judging(db: Session, run: _Run, result_ids: List[Any]) -> _Judging:
    from rhesis.backend.app.services.endpoint_report import unreported_targets
    from rhesis.backend.app.utils.user_model_utils import text_model_for

    # Loaded with its test set and endpoint, which the run's own row raises on.
    test_run = get_test_run(db, run.test_run_id, organization_id=run.organization_id)
    sources = _sources(db, run, test_run, result_ids)
    endpoint = test_run.endpoint
    project_id = str(endpoint.project_id) if endpoint and endpoint.project_id else None
    configs = {str(i): s.configs for i, s in sources.items()}
    return _Judging(
        sources=sources,
        finished=finished_plays(db, test_run),
        evaluator_options=dict(
            model=run.evaluation_model,
            text_model=text_model_for(db, run.user_id, run.evaluation_model),
            connector_metric_sender=connector_metric_sender(
                project_id, endpoint.environment if endpoint else None, run.organization_id
            ),
            metric_models=resolve_metric_judge_models(db, run.organization_id, configs),
            require_model=True,
            unreported_targets=unreported_targets(endpoint) if endpoint else {},
            evaluation_timeout=resolve_project_evaluation_timeout(db, run.project_id or None),
        ),
    )


def _metrics_of(judging: _Judging, run: _Run, source: _Source) -> Dict:
    if not source.configs:
        return {}
    # A stored trace is held to the same rule as when it was recorded: a conversation whose
    # turns carry no stamps leaves its turn metrics not judged.
    return run_on_thread_loop(
        judge_test(
            judging.evaluator(),
            source.configs,
            source.test,
            source.output,
            on_error=_judging_failed(source),
            organization_id=run.organization_id,
            project_id=run.project_id,
            user_id=run.user_id,
            in_run=True,
            rescore=True,
        )
    )


def _judge_result(run: _Run, judging: _Judging, result_id: Any) -> Outcome:
    """Judge one stored result's trace again and store the re-score's own result for it. No
    session is open while it is judged."""
    source = judging.sources.get(result_id)
    if source is None:
        return Outcome.FAILED
    # A retried job keeps what it already judged.
    if (source.test_id, source.repeat_index) in judging.finished:
        return Outcome.JUDGED
    if source.test is None:
        logger.warning(f"Result {result_id}: its test is gone and it stored no copy")
        return Outcome.FAILED
    if source.output is None:
        logger.warning(f"Result {result_id}: its stored output doesn't read")
        return Outcome.FAILED
    metrics: Dict[str, Any] = {}
    try:
        metrics = _metrics_of(judging, run, source)
    except Exception as e:
        logger.error(f"Judging result {result_id} again failed: {e}", exc_info=True)
        _judging_failed(source)(e)
    with run.session() as db:
        carry_overrides(metrics, _earlier_overrides(db, result_id, source.trace_id))
        create_test_result_record(
            db,
            source.test,
            run.test_run_id,
            source.test_id,
            run.organization_id,
            run.user_id,
            metrics,
            source.output,
            source.trace_id,
            repeat_index=source.repeat_index,
        )
        db.commit()
    return Outcome.JUDGED


def _with_one_retry(step: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    """Run a phase, again once if another writer took the spans in the other order or an
    earlier root arrived meanwhile (the evaluation re-raises what it would retry on)."""
    try:
        return step()
    except NotFirstRootError:
        return step()
    except OperationalError as e:
        if not isinstance(e.orig, DeadlockDetected):
            raise
        return step()


def _together(turns: Executor, phases: List[Callable[[], Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Every turn's evaluation, judged on ``turns``."""
    # Attributed again: the pool's threads are not the one the trace is judged on.
    futures = [turns.submit(with_usage_attribution(_with_one_retry), phase) for phase in phases]
    try:
        return [future.result() for future in futures]
    except Exception:
        # The trace has failed either way: don't pay for the turns that haven't started.
        for future in futures:
            future.cancel()
        raise


def _verdicts_of(phases: List[Dict[str, Any]]) -> Verdicts:
    """Each metric's verdict for the trace: it failed if it failed any unit it judged."""
    merged: Verdicts = {}
    for phase in phases:
        for name, verdict in (phase.get("verdicts") or {}).items():
            merged[name] = max(merged.get(name, verdict), verdict, key=_VERDICT_RANK.__getitem__)
    return merged


def _judge_trace(
    run: _Run, trace_id: str, *, metric_ids: List[str], turns: Executor
) -> Tuple[Outcome, Verdicts]:
    """Judge one production trace again: its turns, then the conversation if it is one."""
    from rhesis.backend.jobs.telemetry.evaluate import (
        evaluate_conversation_trace_metrics,
        evaluate_turn_trace_metrics,
    )

    with run.session() as db:
        roots = [
            (str(r.id), bool(r.conversation_id))
            for r in root_span_rows(db, run.project_id, trace_id)
        ]
    context = (trace_id, run.project_id, run.organization_id)
    options = {
        "rescore_run_id": run.test_run_id,
        "metric_ids": metric_ids,
        "evaluation_model_id": run.evaluation_model_id,
    }
    judged = _together(
        turns,
        [
            partial(evaluate_turn_trace_metrics.run, *context, root_span_id=root_id, **options)
            for root_id, _ in roots
        ],
    )
    out_of_tokens = any(phase.get("status") == Outcome.QUOTA_EXCEEDED for phase in judged)
    if not out_of_tokens and any(conversation for _, conversation in roots):
        conversation = _with_one_retry(
            partial(evaluate_conversation_trace_metrics.run, *context, **options)
        )
        judged.append(conversation)
        out_of_tokens = conversation.get("status") == Outcome.QUOTA_EXCEEDED
    outcome = Outcome.QUOTA_EXCEEDED if out_of_tokens else Outcome.JUDGED
    return outcome, _verdicts_of(judged)


def _judge_all(
    run: _Run,
    items: List[Any],
    judge: Callable[[Any], Tuple[Outcome, Verdicts]],
    on_progress: Optional[Callable[[int, int], None]],
    report: _Report,
) -> Counter:
    def judged(item: Any) -> Tuple[Outcome, Verdicts]:
        if run.stopped():
            return Outcome.NOT_STARTED, {}
        try:
            outcome, verdicts = judge(item)
        except Exception as e:
            logger.error(f"Re-scoring {item} failed: {e}", exc_info=True)
            return Outcome.FAILED, {}
        if outcome is Outcome.QUOTA_EXCEEDED:
            run.out_of_tokens.set()
        return outcome, verdicts

    counts: Counter = Counter()
    with ThreadPoolExecutor(max_workers=RESCORE_CONCURRENCY) as pool:
        futures = [pool.submit(with_usage_attribution(judged), item) for item in items]
        for future in as_completed(futures):
            outcome, verdicts = future.result()
            counts[outcome] += 1
            report.add(outcome, verdicts)
            if on_progress:
                on_progress(counts[Outcome.JUDGED] + counts[Outcome.FAILED], len(items))
    return counts


def _stop_reason(counts: Counter, total: int) -> Optional[str]:
    judged = counts[Outcome.JUDGED]
    if counts[Outcome.QUOTA_EXCEEDED]:
        return (
            f"Stopped after {judged} of {total} traces: the organization reached its "
            "model token limit."
        )
    if counts[Outcome.NOT_STARTED]:
        return f"Stopped after {judged} of {total} traces."
    return None


def _picked_metrics(db: Session, test_run: models.TestRun) -> Dict[str, str]:
    """The run's picked metrics that still exist, ``{id: name}``."""
    picked = run_config_of(test_run).get(RunConfigKey.METRICS.value) or []
    ids = [str(entry["id"]) for entry in picked]
    found = {
        str(m.id): m.name or m.class_name
        for m in get_metrics_by_ids(db, str(test_run.organization_id), ids)
    }
    if not found:
        raise TestExecutionError("None of the chosen metrics exists any more.")
    return {i: found[i] for i in ids if i in found}


def _judge_window(
    run: _Run,
    trace_ids: List[str],
    metrics: Dict[str, str],
    on_progress: Optional[Callable[[int, int], None]],
    report: _Report,
) -> Counter:
    """Judge a window's traces, their turns on a pool of their own: a trace waits on its
    turns, and would wait for ever on work queued behind it in the same pool."""
    report.start(len(trace_ids), list(metrics.values()))
    with ThreadPoolExecutor(max_workers=RESCORE_TURN_CONCURRENCY) as turns:
        judge = partial(_judge_trace, run, metric_ids=list(metrics), turns=turns)
        counts = _judge_all(run, trace_ids, judge, on_progress, report)
    report.write()
    return counts


def _run_context(test_run: models.TestRun, evaluation_model: Any) -> _Run:
    return _Run(
        test_run_id=str(test_run.id),
        organization_id=str(test_run.organization_id),
        user_id=str(test_run.user_id or ""),
        project_id=str(test_run.project_id or ""),
        deadline=run_deadline(),
        celery_task_id=(test_run.attributes or {}).get("task_id"),
        evaluation_model=evaluation_model,
        evaluation_model_id=run_config_of(test_run).get(RunConfigKey.EVALUATION_MODEL_ID.value),
    )


def _finish_window(session: Session, test_run: models.TestRun, counts: Counter, total: int):
    """A window's results are rows, not test results, so its status is set here."""
    if is_task_revoked((test_run.attributes or {}).get("task_id")):
        status = RunStatus.CANCELLED
    elif counts[Outcome.JUDGED] == total:
        status = RunStatus.COMPLETED
    elif counts[Outcome.JUDGED]:
        status = RunStatus.PARTIAL
    else:
        status = RunStatus.FAILED
    update_test_run_status(session, test_run, status.value)
    session.commit()


def execute_rescore(
    session: Session,
    test_run: models.TestRun,
    rescore: Rescore,
    on_progress: Optional[Callable[[int, int], None]] = None,
    on_emit: Optional[Callable[[str], None]] = None,
    on_metadata: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Judge the traces ``rescore`` names again, as ``test_run``'s results. ``on_metadata``
    stores a production re-score's counts on its job."""
    start = datetime.now(timezone.utc)
    if rescore.source_run_id is not None:
        items = newest_result_ids(session, rescore.source_run_id)
        run = _run_context(test_run, resolve_run_models(session, test_run).evaluation)
        judging = _judging(session, run, items)
        judge_items = partial(
            _judge_all, run, items, lambda item: (_judge_result(run, judging, item), {})
        )
    else:
        metrics = _picked_metrics(session, test_run)
        items = rescore.window.traces(session, test_run.project_id)[0]
        run = _run_context(test_run, None)
        judge_items = partial(_judge_window, run, items, metrics)
    update_test_run_start(session, test_run, ExecutionMode.PARALLEL, len(items), start)
    # Each trace is judged in its own session; this one holds nothing open meanwhile.
    session.commit()
    if on_emit:
        on_emit(f"Re-scoring {len(items)} traces")

    report = _Report(on_metadata if rescore.window is not None else None)
    counts = judge_items(on_progress, report)
    reason = _stop_reason(counts, len(items))
    if reason and on_emit:
        on_emit(reason)
    elapsed = (datetime.now(timezone.utc) - start).total_seconds()
    if rescore.window is not None:
        _finish_window(session, test_run, counts, len(items))
        # Production traces aren't test executions.
        return create_execution_result(
            test_run, 0, ExecutionMode.PARALLEL, traces=len(items), execution_time=elapsed
        )
    if is_task_revoked(run.celery_task_id):
        update_test_run_status(session, test_run, RunStatus.CANCELLED.value)
        session.commit()
    trigger_results_collection(test_run, [{"status": o.value} for o in counts.elements()])
    return create_execution_result(
        test_run, len(items), ExecutionMode.PARALLEL, execution_time=elapsed
    )
