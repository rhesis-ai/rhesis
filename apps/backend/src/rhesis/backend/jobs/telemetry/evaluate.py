"""Celery tasks for trace metrics evaluation.

Every project trace metric is judged once, when its target can be: turn and per-span
targets as each turn arrives (evaluate_turn_trace_metrics), and in a conversation the
``conversation`` and ``run`` targets once it has gone quiet
(evaluate_conversation_trace_metrics, debounced). A trace with no conversation is judged
whole as its turn arrives. ``judged_in_phase`` holds the rule.
"""

import logging
import time
from typing import Any, Collection, Dict, List, Optional

from celery.exceptions import SoftTimeLimitExceeded
from psycopg.errors import DeadlockDetected
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import AISpanAttributes, MetricEntryKey, TraceMetricsSection
from rhesis.backend.app.crud.telemetry import NotFirstRootError
from rhesis.backend.app.database import (
    SessionLocal,
    bind_scope_to_session,
    get_db_with_tenant_variables,
)
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.schemas.rescore_metadata import RescoreVerdict
from rhesis.backend.app.services.metric_results import effective_verdict, entry_error
from rhesis.backend.app.services.telemetry.evaluation_context import (
    CONVERSATION_PHASE,
    TRACE_PHASE,
    TURN_PHASE,
    build_evaluator,
    merge_metric_results,
    project_metric_configs,
)
from rhesis.backend.app.services.telemetry.evaluation_results import (
    mark_skipped_at_token_limit,
    record_conversation_results,
    record_turn_results,
    rescore_match,
)
from rhesis.backend.app.services.telemetry.evaluation_trace import load_evaluation_trace
from rhesis.backend.app.services.telemetry.ingest_pending import wait_until_stored
from rhesis.backend.app.services.telemetry.trace_metrics_cache import conversation_judged
from rhesis.backend.app.services.telemetry.trace_metrics_config import (
    evaluation_enabled,
    project_conversation_quiet_seconds,
    project_trace_metrics_config,
)
from rhesis.backend.app.services.telemetry.trace_settings import (
    DEFAULT_SAMPLING_RATE,
    sampled_in,
)
from rhesis.backend.celery.core import app
from rhesis.backend.metrics.applicability import without_text
from rhesis.backend.metrics.inputs import ResponseTrace, TraceLoader
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.arguments import judged_input_output
from rhesis.sdk.metrics.trace_text import keep_root
from rhesis.telemetry.constants import ConversationContext

logger = logging.getLogger(__name__)

CONVERSATION_INPUT_KEY = "rhesis.conversation.input"
CONVERSATION_OUTPUT_KEY = "rhesis.conversation.output"
CONVERSATION_ENDED_KEY = ConversationContext.SpanAttributes.CONVERSATION_ENDED


def _should_evaluate(config: Optional[Dict[str, Any]], trace_id: str) -> bool:
    """Check if the project assigned trace metrics, has evaluation on, and samples the trace in."""
    if not evaluation_enabled(config):
        return False
    return sampled_in(trace_id, config.get("sampling_rate", DEFAULT_SAMPLING_RATE))


def _turn_root_span(db: Session, trace_id: str, root_span_id: Optional[str]):
    """The root span a turn evaluation targets: *root_span_id*, else the latest one."""
    query = db.query(models.Trace).filter(models.Trace.parent_span_id.is_(None))
    if root_span_id:
        return query.filter(models.Trace.id == root_span_id).first()
    return (
        query.filter(models.Trace.trace_id == trace_id)
        .order_by(models.Trace.start_time.desc())
        .first()
    )


def _conversation_root_spans(db: Session, trace_id: str) -> List[models.Trace]:
    """The conversation's root spans, first root first (start_time, then id, as everywhere)."""
    return (
        db.query(models.Trace)
        .filter(models.Trace.trace_id == trace_id, models.Trace.parent_span_id.is_(None))
        .order_by(models.Trace.start_time.asc(), models.Trace.id.asc())
        .all()
    )


def _belongs_to_test_run(root_span: models.Trace) -> bool:
    return root_span.test_run_id is not None or root_span.test_result_id is not None


def _load_evaluation_config(
    db: Session, trace_id: str, organization_id: str, project_id: str, force: bool = False
) -> Optional[Dict[str, Any]]:
    """The project's trace metrics config, or None when evaluation is off (or sampled out).
    A forced evaluation (a re-score someone asked for) is neither switched off nor sampled."""
    config = project_trace_metrics_config(db, organization_id, project_id)
    if config is None:
        logger.warning(f"Project {project_id} not found for trace {trace_id}")
        return None
    if not force and not _should_evaluate(config, trace_id):
        return None
    return config


def _already_evaluated(root_span: models.Trace) -> bool:
    """Turn metrics were evaluated for this span. ``trace_metrics_processed_at`` is only set
    after a real evaluation, not after a skipped one, so a skipped span gets a second chance."""
    return bool(
        root_span.trace_metrics_processed_at
        and (root_span.trace_metrics or {}).get(TraceMetricsSection.TURN.value)
    )


def _turn_trace_loader(
    root_span: models.Trace, organization_id: str, project_id: str
) -> TraceLoader:
    """Reads one turn's trace. The turns of a conversation share a trace id, so the stored
    trace holds every turn; only this turn's root is kept, numbered for a judge reading the
    trace as it is in the whole trace."""
    root_id, trace_id, span_id = str(root_span.id), root_span.trace_id, str(root_span.span_id)
    arrived_under = (root_span.attributes or {}).get(AISpanAttributes.SOURCE_TRACE_ID)

    def load() -> Optional[Trace]:
        if arrived_under:
            # Spans of a re-filed turn that are still queued are marked with the id they came with.
            wait_until_stored(organization_id, project_id, arrived_under)
        trace = load_evaluation_trace(trace_id, organization_id, project_id)
        if trace is None:
            # The turn may have joined its conversation's trace since its root was read.
            with get_db_with_tenant_variables(organization_id, "", project_id) as db:
                root = _turn_root_span(db, trace_id, root_id)
            if root:
                trace = load_evaluation_trace(root.trace_id, organization_id, project_id)
        if trace is None:
            return None
        return keep_root(trace, span_id)

    return load


def _verdict(entry: Dict[str, Any]) -> RescoreVerdict:
    if entry.get(MetricEntryKey.NOT_APPLICABLE.value):
        return RescoreVerdict.NOT_APPLICABLE
    passed = effective_verdict(entry)
    if passed is not None:
        return RescoreVerdict.PASSED if passed else RescoreVerdict.FAILED
    return RescoreVerdict.ERROR if entry_error(entry) else RescoreVerdict.INCONCLUSIVE


def _verdicts(judged: Dict[str, Any]) -> Dict[str, RescoreVerdict]:
    """What each metric came to in one phase, for the counts a re-score reports."""
    return {
        str(name): _verdict(entry)
        for name, entry in (judged.get("metrics") or {}).items()
        if isinstance(entry, dict)
    }


def _judge(
    evaluator: Any,
    metric_configs: List[Any],
    invalid_metrics: Dict[str, Any],
    trace: Any,
) -> Dict[str, Any]:
    """One phase's results as stored on the span: the metrics and how long they took."""
    start_time = time.time()
    results = merge_metric_results(evaluator.evaluate(metric_configs, trace), invalid_metrics)
    return {
        "execution_time": round((time.time() - start_time) * 1000, 1),
        "metrics": results,
    }


@app.task(bind=True, max_retries=3, default_retry_delay=60)
def evaluate_turn_trace_metrics(
    self,
    trace_id: str,
    project_id: str,
    organization_id: str,
    root_span_id: Optional[str] = None,
    force: bool = False,
    metric_ids: Optional[List[str]] = None,
) -> dict:
    """Evaluate the trace metrics one stored turn can be judged with.

    Queued once per root span, only for projects with trace metrics, by
    ``EnrichmentService.dispatch_for_spans`` (the spans were enriched when stored). In a
    conversation these are the turn and per-span targets, and the turn also schedules the
    debounced conversation evaluation. A trace with no conversation is the whole run, so
    every metric but ``conversation`` is judged here.

    Args:
        root_span_id: DB primary key of the root span to evaluate.
            When provided the task targets that exact span, avoiding
            a race where the ``trace_id``-based fallback query picks
            up a newer turn in the same conversation.  ``None`` falls
            back to the latest root span.
        force: Judge the turn again even if it was evaluated, and leave the conversation
            to the caller (a re-score runs it itself).
        metric_ids: Judge only these metrics, and keep the span's results of the others.
    """
    db: Session = SessionLocal()

    try:
        bind_scope_to_session(db, organization_id, "", project_id)

        root_span = _turn_root_span(db, trace_id, root_span_id)
        if root_span:
            # The turn may have joined its conversation's trace since it was queued.
            trace_id = root_span.trace_id

        config = _load_evaluation_config(db, trace_id, organization_id, project_id, force)
        if config is None:
            return {"status": "skipped", "trace_id": trace_id}

        if not root_span:
            logger.warning(f"No root span found for trace {trace_id}")
            return {"status": "no_root_span", "trace_id": trace_id}

        if not force and _already_evaluated(root_span):
            logger.debug(
                f"Turn metrics already evaluated for span {root_span.id} "
                f"(trace {trace_id}), skipping"
            )
            return {"status": "already_evaluated", "trace_id": trace_id}

        input_text = (root_span.attributes or {}).get(CONVERSATION_INPUT_KEY, "")
        output_text = (root_span.attributes or {}).get(CONVERSATION_OUTPUT_KEY, "")

        has_conversation = bool(root_span.conversation_id)
        # A forced evaluation's caller judges the conversation itself. With no metric that
        # waits for the conversation there is nothing to schedule, and scheduling anyway
        # would tell the trace it is waiting for a run that reports no metrics and
        # changes nothing.
        schedules_conversation = (
            has_conversation
            and not force
            and _has_conversation_metrics(db, organization_id, project_id, config, metric_ids)
        )
        # The app marked this turn the conversation's last (``end_conversation`` in the SDK).
        conversation_ended = bool((root_span.attributes or {}).get(CONVERSATION_ENDED_KEY))
        metric_configs, invalid_metrics = project_metric_configs(
            db,
            organization_id,
            project_id,
            config,
            TURN_PHASE if has_conversation else TRACE_PHASE,
            metric_ids,
        )

        if not (metric_configs or invalid_metrics):
            logger.info(f"No project trace metrics apply to trace {trace_id}")
            if schedules_conversation:
                _schedule_debounced_conversation_eval(
                    db, trace_id, project_id, organization_id, conversation_ended
                )
            return {"status": "no_metrics", "trace_id": trace_id}

        try:
            evaluator = build_evaluator(db, project_id, trace_id, organization_id, root_span)
        except QuotaExceededError as e:
            logger.info(f"Skipping trace {trace_id} evaluation: {e}")
            mark_skipped_at_token_limit(db, organization_id, [root_span])
            if schedules_conversation:
                _schedule_debounced_conversation_eval(
                    db, trace_id, project_id, organization_id, conversation_ended
                )
            return {"status": "quota_exceeded", "trace_id": trace_id}

        # End the read transaction so the connection goes back to the pool for the trace
        # read and the judge calls; the writes below open a new one (GUCs re-applied on begin).
        db.commit()
        loader = _turn_trace_loader(root_span, organization_id, project_id)
        if input_text or output_text:
            trace = ResponseTrace(input=input_text, output=output_text, loader=loader)
        else:
            # Not called through Rhesis: the turn is what the trace itself recorded.
            trace = loader()
            if trace is None or not trace.root_spans:
                logger.warning(f"No stored spans to evaluate for trace {trace_id}")
                return {"status": "no_root_span", "trace_id": trace_id}
            if not any(judged_input_output(trace)):
                metric_configs, untextual = without_text(metric_configs)
                invalid_metrics = {**invalid_metrics, **untextual}
        turn_metrics = _judge(evaluator, metric_configs, invalid_metrics, trace)

        rescored = None if metric_ids is None else rescore_match(db, metric_ids)
        if not record_turn_results(db, root_span, turn_metrics, metric_configs, rescored=rescored):
            return {"status": "no_root_span", "trace_id": trace_id}
        # Recording read the span again, which may have moved while it was judged.
        trace_id = root_span.trace_id

        logger.info(
            f"Completed turn metrics evaluation for trace {trace_id}: "
            f"{len(turn_metrics['metrics'])} metrics in {turn_metrics['execution_time']:.0f}ms"
        )

        if schedules_conversation:
            _schedule_debounced_conversation_eval(
                db, trace_id, project_id, organization_id, conversation_ended
            )

        return {
            "status": "success",
            "trace_id": trace_id,
            "span_id": root_span.span_id,
            "metrics_count": len(turn_metrics.get("metrics", {})),
            "verdicts": _verdicts(turn_metrics),
        }

    except (IOError, ConnectionError, SoftTimeLimitExceeded, OSError) as e:
        logger.warning(f"Transient error in turn eval for trace {trace_id}: {e}")
        raise self.retry(exc=e)

    except OperationalError as e:
        # Another writer of the trace's spans took them in the other order: try again.
        if not isinstance(e.orig, DeadlockDetected):
            raise
        logger.warning(f"Deadlock in turn eval for trace {trace_id}, retrying: {e}")
        raise self.retry(exc=e)

    except Exception as e:
        logger.error(
            f"Turn metrics evaluation failed for trace {trace_id}: {e}",
            exc_info=True,
        )
        raise

    finally:
        db.close()


@app.task(bind=True, max_retries=3, default_retry_delay=60)
def evaluate_conversation_trace_metrics(
    self,
    trace_id: str,
    project_id: str,
    organization_id: str,
    force: bool = False,
    metric_ids: Optional[List[str]] = None,
) -> dict:
    """Evaluate a conversation's whole-trace metrics once it has gone quiet (debounced).

    A conversation is one trace id with one root span per turn (the SDK, the invoker and
    OTLP ingest all file it so), so the stored trace holds every turn. Judges the metrics
    targeting ``conversation`` or ``run``.

    Args:
        force: Judge it even when the project's evaluation is off or samples it out.
        metric_ids: Judge only these metrics, and keep the trace's results of the others.
    """
    db: Session = SessionLocal()
    conversation_judged(trace_id, project_id, organization_id)

    try:
        bind_scope_to_session(db, organization_id, "", project_id)

        config = _load_evaluation_config(db, trace_id, organization_id, project_id, force)
        if config is None:
            return {"status": "skipped", "trace_id": trace_id}

        metric_configs, invalid_metrics = project_metric_configs(
            db, organization_id, project_id, config, CONVERSATION_PHASE, metric_ids
        )
        if not (metric_configs or invalid_metrics):
            logger.info(f"No conversation project trace metrics for trace {trace_id}")
            return {"status": "no_metrics", "trace_id": trace_id}

        root_spans = _conversation_root_spans(db, trace_id)
        if not root_spans:
            return {"status": "no_spans", "trace_id": trace_id}
        # A test run judges its conversations with its own metrics; a re-score may ask.
        if not force and _belongs_to_test_run(root_spans[0]):
            return {"status": "test_run", "trace_id": trace_id}

        trace = load_evaluation_trace(trace_id, organization_id, project_id)
        if trace is None or not trace.messages().messages:
            return {"status": "no_conversation", "trace_id": trace_id}
        trace.conversation_id = root_spans[0].conversation_id

        try:
            evaluator = build_evaluator(db, project_id, trace_id, organization_id, root_spans[0])
        except QuotaExceededError as e:
            logger.info(f"Skipping conversation {trace_id} evaluation: {e}")
            mark_skipped_at_token_limit(db, organization_id, root_spans)
            return {"status": "quota_exceeded", "trace_id": trace_id}

        # End the read transaction so the connection goes back to the pool for the
        # judge calls; the writes below open a new one (GUCs re-applied on begin).
        db.commit()
        conversation_metrics = _judge(evaluator, metric_configs, invalid_metrics, trace)

        # The first root is the conversation's one home for its results and verdict.
        rescored = None if metric_ids is None else rescore_match(db, metric_ids)
        if not record_conversation_results(
            db, root_spans[0], conversation_metrics, metric_configs, rescored=rescored
        ):
            return {"status": "no_spans", "trace_id": trace_id}

        logger.info(
            f"Completed conversation metrics evaluation for trace {trace_id}: "
            f"{len(conversation_metrics['metrics'])} metrics "
            f"in {conversation_metrics['execution_time']:.0f}ms"
        )

        return {
            "status": "success",
            "trace_id": trace_id,
            "span_id": root_spans[0].span_id,
            "metrics_count": len(conversation_metrics.get("metrics", {})),
            "verdicts": _verdicts(conversation_metrics),
        }

    except (IOError, ConnectionError, SoftTimeLimitExceeded, OSError) as e:
        logger.warning(f"Transient error in conversation eval for trace {trace_id}: {e}")
        raise self.retry(exc=e)

    except OperationalError as e:
        # Another writer of the trace's spans took them in the other order: try again.
        if not isinstance(e.orig, DeadlockDetected):
            raise
        logger.warning(f"Deadlock in conversation eval for trace {trace_id}, retrying: {e}")
        raise self.retry(exc=e)

    except NotFirstRootError as e:
        # An earlier root arrived after the roots were read: the retry reads them again.
        logger.info(f"First root of trace {trace_id} changed, retrying: {e}")
        raise self.retry(exc=e)

    except Exception as e:
        logger.error(
            f"Conversation metrics evaluation failed for trace {trace_id}: {e}",
            exc_info=True,
        )
        raise

    finally:
        db.close()


def _has_conversation_metrics(
    db: Session,
    organization_id: str,
    project_id: str,
    config: Dict[str, Any],
    metric_ids: Optional[Collection[str]],
) -> bool:
    """Whether any of the project's metrics wait for the conversation to go quiet.

    An invalid one counts, as it does in the conversation evaluation itself, which
    records its error rather than skipping the run.
    """
    try:
        metric_configs, invalid_metrics = project_metric_configs(
            db, organization_id, project_id, config, CONVERSATION_PHASE, metric_ids
        )
    except Exception:
        # An extra wait costs less than an evaluation that never runs, so schedule.
        logger.warning(
            f"Could not read conversation metrics for project {project_id}; scheduling anyway",
            exc_info=True,
        )
        return True
    return bool(metric_configs or invalid_metrics)


def _schedule_debounced_conversation_eval(
    db: Session,
    trace_id: str,
    project_id: str,
    organization_id: str,
    ended: bool = False,
) -> None:
    """Schedule/reset the conversation evaluation for after the project's quiet period,
    or run it now when the app marked this turn the last (``ended``).

    Skips scheduling when the conversation has already been marked
    complete (e.g. by Penelope finishing a multi-turn test), since
    an immediate evaluation was already dispatched.
    """
    try:
        from rhesis.backend.app.services.telemetry.trace_metrics_cache import (
            is_conversation_complete,
            schedule_conversation_eval,
            signal_conversation_complete,
        )

        if is_conversation_complete(trace_id, project_id, organization_id):
            logger.debug(
                f"Conversation {trace_id} already marked complete, skipping debounce scheduling"
            )
            return

        if ended:
            signal_conversation_complete(trace_id, project_id, organization_id)
            return

        quiet = project_conversation_quiet_seconds(db, organization_id, project_id)
        schedule_conversation_eval(trace_id, project_id, organization_id, quiet)
    except Exception as e:
        logger.warning(f"Failed to schedule conversation eval for trace {trace_id}: {e}")
