"""Store one production evaluation's results and the span's verdict, in one transaction.

The span row is locked first, so a turn and a conversation evaluation of the same first
root take turns: the later one derives the verdict from both stored sections, never from
a copy read before the other committed.

A re-score of some metrics first removes their results from every phase of the trace
(``clear_metric_results``), then each phase merges its new entries into what the span
already holds (``merge=True``) instead of replacing the phase whole.
"""

import logging
from typing import Any, Collection, Dict, Iterable, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TRACE_SKIPPED_STATUS, EntityType, TraceMetricsSection
from rhesis.backend.app.crud.metric_result import SubjectKey, replace_results
from rhesis.backend.app.crud.telemetry import (
    lock_span,
    require_first_root,
    root_span_rows,
    update_trace_conversation_metrics,
    update_trace_turn_metrics,
)
from rhesis.backend.app.services.annotation_override.trace import (
    settle_after_evaluation,
    settle_after_removal,
)
from rhesis.backend.app.services.metric_results import METRICS_KEY, store_trace_rows
from rhesis.backend.app.utils.crud_utils import get_or_create_status

logger = logging.getLogger(__name__)


def _locked(db: Session, span: models.Trace) -> Optional[models.Trace]:
    locked = lock_span(db, span.id)
    if locked is None:
        logger.warning(f"Span {span.id} of trace {span.trace_id} is gone; results not stored")
    return locked


def _section_metrics(span: models.Trace, section: TraceMetricsSection) -> Dict[str, Any]:
    data = (span.trace_metrics or {}).get(section.value)
    metrics = data.get(METRICS_KEY) if isinstance(data, dict) else None
    return metrics if isinstance(metrics, dict) else {}


def _merged(
    span: models.Trace, section: TraceMetricsSection, results: Dict[str, Any]
) -> Dict[str, Any]:
    """``results`` over the entries the span already holds for ``section``, by metric name."""
    return {**results, METRICS_KEY: {**_section_metrics(span, section), **results[METRICS_KEY]}}


def record_turn_results(
    db: Session,
    root_span: models.Trace,
    turn_metrics: Dict[str, Any],
    configs: Iterable[Any],
    merge: bool = False,
) -> bool:
    """Store a turn's results on its root span and settle its verdict. False if the span
    no longer exists. ``merge`` keeps the span's results of other metrics."""
    span = _locked(db, root_span)
    if span is None:
        db.rollback()
        return False
    rows = turn_metrics[METRICS_KEY]
    store_trace_rows(db, span, span.span_id, rows, configs, replace_all=not merge)
    if merge:
        turn_metrics = _merged(span, TraceMetricsSection.TURN, turn_metrics)
    update_trace_turn_metrics(db, span_id=str(span.id), turn_metrics=turn_metrics)
    settle_after_evaluation(db, span, TraceMetricsSection.TURN)
    db.commit()
    return True


def record_conversation_results(
    db: Session,
    first_root: models.Trace,
    conversation_metrics: Dict[str, Any],
    configs: Iterable[Any],
    merge: bool = False,
) -> bool:
    """Store a conversation's results on the trace's first root and settle its verdict.
    False if the span no longer exists; NotFirstRootError, writing nothing, if it isn't
    the trace's first root. ``merge`` keeps the span's results of other metrics."""
    span = _locked(db, first_root)
    if span is None:
        db.rollback()
        return False
    # Before any row is written: a root that arrived late may be first now, and writing
    # under the wrong one would also wait on the real one's lock.
    require_first_root(db, span)
    rows = conversation_metrics[METRICS_KEY]
    store_trace_rows(db, span, None, rows, configs, replace_all=not merge)
    if merge:
        conversation_metrics = _merged(span, TraceMetricsSection.CONVERSATION, conversation_metrics)
    update_trace_conversation_metrics(
        db=db, first_root=span, conversation_metrics=conversation_metrics
    )
    settle_after_evaluation(db, span, TraceMetricsSection.CONVERSATION)
    db.commit()
    return True


def _without(trace_metrics: Any, names: Collection[str]) -> Optional[Dict[str, Any]]:
    """``trace_metrics`` without the entries of ``names`` in either phase, a phase left with
    none dropped; None when nothing was removed."""
    if not isinstance(trace_metrics, dict):
        return None
    kept = dict(trace_metrics)
    removed = False
    for section in TraceMetricsSection:
        data = kept.get(section.value)
        metrics = data.get(METRICS_KEY) if isinstance(data, dict) else None
        if not isinstance(metrics, dict) or not set(metrics) & set(names):
            continue
        removed = True
        left = {name: entry for name, entry in metrics.items() if name not in names}
        if left:
            kept[section.value] = {**data, METRICS_KEY: left}
        else:
            kept.pop(section.value)
    return kept if removed else None


def clear_metric_results(
    db: Session, project_id: Any, trace_id: str, metric_names: Collection[str]
) -> List[models.Trace]:
    """Remove the results of ``metric_names`` from every phase of the trace, rows and span
    entries, and settle each changed span's verdict, before a re-score writes them again.
    A metric moved from "Each turn" to "The conversation" leaves no turn result behind.
    Returns the trace's root spans, first root first; commits."""
    names = set(metric_names)
    roots = root_span_rows(db, project_id, trace_id)
    # One fixed order, so concurrent writers lock the same spans in the same order.
    for root in sorted(roots, key=lambda span: str(span.id)):
        span = lock_span(db, root.id)
        if span is None:
            continue
        kept = _without(span.trace_metrics, names)
        if kept is not None:
            span.trace_metrics = kept
            settle_after_removal(db, span)
        replace_results(db, SubjectKey.for_trace(project_id, trace_id, span.span_id), names, [])
    replace_results(db, SubjectKey.for_trace(project_id, trace_id, None), names, [])
    db.commit()
    return roots


def mark_skipped_at_token_limit(
    db: Session, organization_id: str, spans: Iterable[Optional[models.Trace]]
) -> None:
    """Show these spans as not evaluated because of the token limit.

    A span that already has a status (an earlier result or a reviewer's verdict) keeps it.
    Each is checked under its row lock, so a verdict committed meanwhile is seen."""
    # One fixed order, so concurrent writers lock the same spans in the same order.
    ids = sorted({span.id for span in spans if span is not None}, key=str)
    locked = (lock_span(db, span_id) for span_id in ids)
    pending = [span for span in locked if span is not None and span.trace_metrics_status_id is None]
    if pending:
        status = get_or_create_status(
            db, TRACE_SKIPPED_STATUS, EntityType.TRACE, organization_id=organization_id
        )
        for span in pending:
            span.trace_metrics_status_id = status.id
    db.commit()
