"""A root span's live-scoring results in the shape the API serves as ``trace_metrics``.

Results are ``metric_result`` rows: a turn's on its root span's subject, a conversation's
anchored on the trace's first root. Reviewers' turn verdicts come from their annotations.
"""

from datetime import datetime, timezone
from typing import Any, Collection, Dict, List, Optional

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import AnnotationTarget, EntityType, MetricResultLevel
from rhesis.backend.app.constants import TraceMetricsSection as Section
from rhesis.backend.app.crud.metric_result import SubjectKey, live_scoring, metric_rows
from rhesis.backend.app.outcomes import Execution, Verdict, classify_metrics
from rhesis.backend.app.services.metric_results import METRICS_KEY, entries_of

#: Key of reviewers' turn verdicts in a span's ``trace_metrics``.
TURN_OVERRIDES_KEY = "turn_overrides"


def live_rows(db: Session, project_id: Any, trace_id: str) -> List[Any]:
    """Every live-scoring row of one trace."""
    table = models.MetricResult
    return metric_rows(
        db, *live_scoring(), table.project_id == project_id, table.trace_id == trace_id
    )


def has_turn_results(db: Session, span: Any) -> bool:
    """Whether live scoring stored results for ``span``'s turn."""
    table = models.MetricResult
    key = SubjectKey.for_trace(span.project_id, span.trace_id, span.span_id)
    return bool(db.scalar(select(exists().where(*key.criteria(), table.deleted_at.is_(None)))))


def _conversation_anchor(rows: List[Any]) -> Optional[Any]:
    """The span row the conversation's results hang off: the trace's first root."""
    return next(
        (
            row.span_row_id
            for row in rows
            if row.subject_span_id is None and row.level == MetricResultLevel.METRIC.value
        ),
        None,
    )


def sections_of(span: Any, rows: List[Any]) -> Dict[str, Any]:
    """The turn and conversation sections ``rows`` (one trace's) hold for ``span``."""
    sections: Dict[str, Any] = {}
    turn = [row for row in rows if row.subject_span_id == span.span_id]
    if turn:
        sections[Section.TURN.value] = {METRICS_KEY: entries_of(turn)}
    if _conversation_anchor(rows) == span.id:
        conversation = [row for row in rows if row.subject_span_id is None]
        sections[Section.CONVERSATION.value] = {METRICS_KEY: entries_of(conversation)}
    return sections


def section_metrics(trace_metrics: Dict[str, Any], section: Section) -> Dict[str, Any]:
    data = trace_metrics.get(section.value)
    metrics = data.get(METRICS_KEY) if isinstance(data, dict) else None
    return metrics if isinstance(metrics, dict) else {}


def _latest_by_span(
    db: Session, spans: List[Any], ignore: Collection[str] = ()
) -> Dict[Any, Dict[tuple, Any]]:
    from rhesis.backend.app.crud.annotation import get_annotations_for_entities

    rows = get_annotations_for_entities(db, EntityType.TRACE.value, [span.id for span in spans])
    found: Dict[Any, Dict[tuple, Any]] = {}
    for span in spans:
        latest = found.setdefault(span.id, {})
        for annotation in rows.get(span.id, []):
            if annotation.status_id is None or str(annotation.id) in ignore:
                continue
            latest.setdefault((annotation.target_type, annotation.target_reference), annotation)
    return found


def latest_verdict_annotations(
    db: Session, span: Any, ignore: Collection[str] = ()
) -> Dict[tuple, Any]:
    """The newest live annotation with a verdict per ``(target_type, target_reference)`` on
    ``span``, leaving out ``ignore`` (an annotation being deleted)."""
    return _latest_by_span(db, [span], ignore)[span.id]


def turn_overrides(
    db: Session, annotations: Dict[tuple, Any], turn_metrics: Dict[str, Any]
) -> Dict[str, Any]:
    """Reviewers' turn verdicts that differ from the turn's automated one, by turn number."""
    # Imported here: the override package imports this module.
    from rhesis.backend.app.services.annotation_override.common import (
        annotation_passed,
        parse_turn_number,
    )

    execution, verdict = classify_metrics(turn_metrics)
    automated = execution == Execution.OK and verdict == Verdict.PASS
    overrides: Dict[str, Any] = {}
    for (target_type, reference), annotation in annotations.items():
        turn = parse_turn_number(reference or "") if target_type == AnnotationTarget.REPLY else None
        if turn is None:
            continue
        passed = annotation_passed(db, annotation)
        if passed == automated:
            continue
        overridden_at = annotation.updated_at or datetime.now(timezone.utc)
        overrides[str(turn)] = {
            "success": passed,
            "override": {
                "original_value": automated,
                "annotation_id": str(annotation.id),
                "overridden_by": str(annotation.user_id),
                "overridden_at": overridden_at.isoformat(),
            },
        }
    return overrides


def span_trace_metrics(
    db: Session,
    span: Any,
    rows: Optional[List[Any]] = None,
    annotations: Optional[Dict[tuple, Any]] = None,
) -> Dict[str, Any]:
    """``span``'s results and reviewers' turn verdicts, as the API serves them. ``rows``
    (the trace's live rows) and ``annotations`` save a query when the caller has them."""
    if rows is None:
        rows = live_rows(db, span.project_id, span.trace_id)
    trace_metrics = sections_of(span, rows)
    if not trace_metrics:
        return trace_metrics
    if annotations is None:
        annotations = latest_verdict_annotations(db, span)
    overrides = turn_overrides(db, annotations, section_metrics(trace_metrics, Section.TURN))
    if overrides:
        trace_metrics[TURN_OVERRIDES_KEY] = overrides
    return trace_metrics


def attach_span_trace_metrics(db: Session, spans: List[Any], roots: List[Any]) -> None:
    """Give each root node of one trace's tree its ``trace_metrics``, in one rows query."""
    if not spans:
        return
    rows = live_rows(db, spans[0].project_id, spans[0].trace_id)
    by_span_id = {span.span_id: span for span in spans}
    root_spans = [by_span_id[node.span_id] for node in roots if node.span_id in by_span_id]
    annotations = _latest_by_span(db, root_spans)
    for node in roots:
        span = by_span_id.get(node.span_id)
        if span is not None:
            node.trace_metrics = span_trace_metrics(db, span, rows, annotations[span.id]) or None
