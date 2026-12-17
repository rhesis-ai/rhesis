"""A re-score run: judge stored traces again, without calling the endpoint.

A test run's re-score judges each of its results on its trace, as the test read when it ran
(``test_result.test_spec``), and stores a result of its own pointing at the same trace. A
production window's judges each trace with the project trace metrics it picked, phase by
phase as live scoring does, into rows of its own. The old results stay either way, and a
reviewer's override of the same metric is carried onto the new row.

A few traces are judged at once, each in its own session.
"""

import copy
import logging
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from functools import partial
from typing import Any, Callable, Dict, List, Optional

from pydantic import ValidationError
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric_result import overrides_on_result, overrides_on_trace
from rhesis.backend.app.crud.project import find_project
from rhesis.backend.app.crud.telemetry import root_span_rows, trace_ids_of_test_results
from rhesis.backend.app.crud.test_result import newest_result_ids
from rhesis.backend.app.crud.test_run import get_test_run
from rhesis.backend.app.database import get_db_with_tenant_variables
from rhesis.backend.app.services.metric_results import carry_overrides
from rhesis.backend.app.services.metric_scope import MetricScopes
from rhesis.backend.app.services.rescore import Rescore
from rhesis.backend.app.services.run_config import RunConfigKey, run_config_of
from rhesis.backend.app.services.run_models import resolve_run_models
from rhesis.backend.app.services.telemetry.trace_metrics_config import trace_metrics_config
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.app.usage_attribution import with_usage_attribution
from rhesis.backend.app.utils.response_extractor import (
    has_endpoint_failure_in_result,
    is_unfinished_conversation,
)
from rhesis.backend.jobs.enums import ExecutionMode, RunStatus
from rhesis.backend.jobs.execution.evaluation import a_evaluate_test
from rhesis.backend.jobs.execution.executors.results import (
    check_existing_result,
    create_test_result_record,
)
from rhesis.backend.jobs.execution.executors.runners import evaluator_for
from rhesis.backend.jobs.execution.run import TestExecutionError, update_test_run_status
from rhesis.backend.jobs.execution.shared import (
    create_execution_result,
    is_task_revoked,
    run_deadline,
    run_on_thread_loop,
    trigger_results_collection,
    update_test_run_start,
)
from rhesis.sdk.spec import TestSpec

logger = logging.getLogger(__name__)

#: Traces judged at once.
RESCORE_CONCURRENCY = 5


class Outcome(StrEnum):
    JUDGED = "judged"
    FAILED = "failed"
    # Also the status a production evaluation returns at the token limit.
    QUOTA_EXCEEDED = "quota_exceeded"
    NOT_STARTED = "not_started"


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


def _scoreable(output: Dict[str, Any]) -> bool:
    """Whether the stored output is a response to judge, not an error the run recorded."""
    return not (
        has_endpoint_failure_in_result(output)
        or is_unfinished_conversation(output)
        or output.get("status") == "error"
    )


def _earlier_overrides(db: Session, result: models.TestResult, trace_id: Optional[str]):
    if trace_id:
        return overrides_on_trace(db, trace_id)
    return overrides_on_result(db, result.id)


def _metrics_of(db: Session, run: _Run, test: models.Test, output: Dict[str, Any]) -> Dict:
    test_run = get_test_run(db, run.test_run_id, organization_id=run.organization_id)
    configs = MetricScopes(
        db, run.organization_id, run.user_id, test_run.test_set, test_run
    ).configs(test)
    if not configs:
        return {}
    evaluator = evaluator_for(
        db, test_run.endpoint, run.organization_id, run.user_id, run.evaluation_model
    )
    # Ends the read transaction, so no connection is held through the judge calls.
    db.commit()
    # A stored trace is held to the same rule as when it was recorded: a conversation whose
    # turns carry no stamps leaves its turn metrics not judged.
    return run_on_thread_loop(
        a_evaluate_test(
            evaluator,
            configs,
            test,
            output,
            organization_id=run.organization_id,
            project_id=run.project_id,
            user_id=run.user_id,
            in_run=True,
            rescore=True,
        )
    )


def _judge_result(run: _Run, result_id: Any) -> Outcome:
    """Judge one stored result's trace again and store the re-score's own result for it."""
    with run.session() as db:
        result = db.get(models.TestResult, result_id)
        # A retried job keeps what it already judged.
        if check_existing_result(
            db,
            run.test_run_id,
            str(result.test_id),
            run.organization_id,
            run.user_id,
            repeat_index=result.repeat_index,
        ):
            return Outcome.JUDGED
        test = as_run(db, result)
        if test is None:
            logger.warning(f"Result {result_id}: its test is gone and it stored no copy")
            return Outcome.FAILED
        output = copy.deepcopy(result.test_output or {})
        trace_id = trace_ids_of_test_results(db, [result.id]).get(result.id)
        if trace_id:
            # So the judges read the stored trace.
            output.setdefault("trace_id", trace_id)
        metrics: Dict[str, Any] = {}
        if _scoreable(output):
            try:
                metrics = _metrics_of(db, run, test, output)
            except Exception as e:
                logger.error(f"Judging result {result_id} again failed: {e}", exc_info=True)
                output["error"] = f"Judging it again failed: {e}"
                output["status"] = "error"
        carry_overrides(metrics, _earlier_overrides(db, result, trace_id))
        create_test_result_record(
            db,
            test,
            run.test_run_id,
            str(result.test_id),
            run.organization_id,
            run.user_id,
            metrics,
            output,
            trace_id,
            repeat_index=result.repeat_index,
        )
        db.commit()
    return Outcome.JUDGED


def _judge_trace(run: _Run, trace_id: str, *, metric_ids: List[str]) -> Outcome:
    """Judge one production trace again: each turn, then the conversation if it is one."""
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
    phases = [
        lambda root_id=root_id: evaluate_turn_trace_metrics.run(
            *context, root_span_id=root_id, **options
        )
        for root_id, _ in roots
    ]
    if any(conversation for _, conversation in roots):
        phases.append(lambda: evaluate_conversation_trace_metrics.run(*context, **options))
    for phase in phases:
        if phase().get("status") == Outcome.QUOTA_EXCEEDED:
            return Outcome.QUOTA_EXCEEDED
    return Outcome.JUDGED


def _judge_all(
    run: _Run,
    items: List[Any],
    judge: Callable[[Any], Outcome],
    on_progress: Optional[Callable[[int, int], None]],
) -> Counter:
    def judged(item: Any) -> Outcome:
        if run.stopped():
            return Outcome.NOT_STARTED
        try:
            outcome = judge(item)
        except Exception as e:
            logger.error(f"Re-scoring {item} failed: {e}", exc_info=True)
            return Outcome.FAILED
        if outcome is Outcome.QUOTA_EXCEEDED:
            run.out_of_tokens.set()
        return outcome

    counts: Counter = Counter()
    with ThreadPoolExecutor(max_workers=RESCORE_CONCURRENCY) as pool:
        futures = [pool.submit(with_usage_attribution(judged), item) for item in items]
        for done, future in enumerate(as_completed(futures), 1):
            counts[future.result()] += 1
            if on_progress:
                on_progress(done, len(items))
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


def _picked_trace_metrics(db: Session, test_run: models.TestRun) -> List[str]:
    """The run's picked metrics that are still trace metrics of its project."""
    project = find_project(db, str(test_run.project_id))
    assigned = {str(i) for i in trace_metrics_config(project).get("metric_ids") or []}
    picked = run_config_of(test_run).get(RunConfigKey.METRICS.value) or []
    kept = [str(entry["id"]) for entry in picked if str(entry["id"]) in assigned]
    if not kept:
        raise TestExecutionError(
            "None of the picked metrics is a trace metric of this project now."
        )
    return kept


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
) -> Dict[str, Any]:
    """Judge the traces ``rescore`` names again, as ``test_run``'s results."""
    start = datetime.now(timezone.utc)
    if rescore.source_run_id is not None:
        items = newest_result_ids(session, rescore.source_run_id)
        run = _run_context(test_run, resolve_run_models(session, test_run).evaluation)
        judge: Callable[[Any], Outcome] = partial(_judge_result, run)
    else:
        metric_ids = _picked_trace_metrics(session, test_run)
        items = rescore.window.traces(session, test_run.project_id)[0]
        run = _run_context(test_run, None)
        judge = partial(_judge_trace, run, metric_ids=metric_ids)
    update_test_run_start(session, test_run, ExecutionMode.PARALLEL, len(items), start)
    # Each trace is judged in its own session; this one holds nothing open meanwhile.
    session.commit()
    if on_emit:
        on_emit(f"Re-scoring {len(items)} traces")

    counts = _judge_all(run, items, judge, on_progress)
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
    else:
        trigger_results_collection(test_run, [{"status": o.value} for o in counts.elements()])
    return create_execution_result(
        test_run, len(items), ExecutionMode.PARALLEL, execution_time=elapsed
    )
