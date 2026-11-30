"""Store one production evaluation's results and the span's verdict, in one transaction.

The span row is locked first, so a turn and a conversation evaluation of the same first
root take turns: the later one derives the verdict from both stored sections, never from
a copy read before the other committed.

A re-score of some metrics judges first, then each phase replaces those metrics' results on
its own span in one locked write (``rescored``), keeping the other metrics' results. Once
every phase of the trace has written, ``remove_stale_results`` drops the re-scored metrics'
results from the phases that didn't judge them again (a metric moved from "Each turn" to
"The conversation"). A re-score that stops partway leaves the old results where nothing new
was written.
"""

import logging
from typing import Any, Collection, Dict, Iterable, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TRACE_SKIPPED_STATUS, EntityType, TraceMetricsSection
from rhesis.backend.app.crud.metric_result import (
    MetricMatch,
    delete_trace_rows_of_metrics,
    metric_names_by_id,
)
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

#: A phase a re-score wrote: its section, on the span with this span id.
WrittenPhase = Tuple[TraceMetricsSection, str]


def rescore_match(db: Session, metric_ids: Collection[str]) -> MetricMatch:
    """The re-scored metrics: their ids, and their current names for results stored
    without an id."""
    names = metric_names_by_id(db, metric_ids)
    return MetricMatch(
        ids=frozenset(map(str, metric_ids)), names=frozenset(n for n in names.values() if n)
    )


def _locked(db: Session, span: models.Trace) -> Optional[models.Trace]:
    locked = lock_span(db, span.id)
    if locked is None:
        logger.warning(f"Span {span.id} of trace {span.trace_id} is gone; results not stored")
    return locked


def _section_metrics(span: models.Trace, section: TraceMetricsSection) -> Dict[str, Any]:
    data = (span.trace_metrics or {}).get(section.value)
    metrics = data.get(METRICS_KEY) if isinstance(data, dict) else None
    return metrics if isinstance(metrics, dict) else {}


def _free_key(name: str, taken: Collection[str]) -> str:
    """``name``, or ``name_1``, ``name_2``… when a kept metric already has it."""
    key, counter = name, 1
    while key in taken:
        key, counter = f"{name}_{counter}", counter + 1
    return key


def _merged(
    span: models.Trace,
    section: TraceMetricsSection,
    results: Dict[str, Any],
    rescored: MetricMatch,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The section with the ``rescored`` metrics' stored entries replaced by ``results``,
    and the new entries under the keys they are stored with. Entries are matched by metric
    id, so a renamed metric's old entry goes and a namesake's stays."""
    kept = {
        name: entry
        for name, entry in _section_metrics(span, section).items()
        if not rescored.matches(name, entry)
    }
    new: Dict[str, Any] = {}
    for name, entry in results[METRICS_KEY].items():
        new[_free_key(name, {*kept, *new})] = entry
    return {**results, METRICS_KEY: {**kept, **new}}, new


def record_turn_results(
    db: Session,
    root_span: models.Trace,
    turn_metrics: Dict[str, Any],
    configs: Iterable[Any],
    rescored: Optional[MetricMatch] = None,
) -> bool:
    """Store a turn's results on its root span and settle its verdict. False if the span
    no longer exists. ``rescored`` replaces only those metrics' results."""
    span = _locked(db, root_span)
    if span is None:
        db.rollback()
        return False
    rows = turn_metrics[METRICS_KEY]
    if rescored is not None:
        turn_metrics, rows = _merged(span, TraceMetricsSection.TURN, turn_metrics, rescored)
    store_trace_rows(db, span, span.span_id, rows, configs, rescored)
    update_trace_turn_metrics(db, span_id=str(span.id), turn_metrics=turn_metrics)
    settle_after_evaluation(db, span, TraceMetricsSection.TURN)
    db.commit()
    return True


def record_conversation_results(
    db: Session,
    first_root: models.Trace,
    conversation_metrics: Dict[str, Any],
    configs: Iterable[Any],
    rescored: Optional[MetricMatch] = None,
) -> bool:
    """Store a conversation's results on the trace's first root and settle its verdict.
    False if the span no longer exists; NotFirstRootError, writing nothing, if it isn't
    the trace's first root. ``rescored`` replaces only those metrics' results."""
    span = _locked(db, first_root)
    if span is None:
        db.rollback()
        return False
    # Before any row is written: a root that arrived late may be first now, and writing
    # under the wrong one would also wait on the real one's lock.
    require_first_root(db, span)
    rows = conversation_metrics[METRICS_KEY]
    if rescored is not None:
        conversation_metrics, rows = _merged(
            span, TraceMetricsSection.CONVERSATION, conversation_metrics, rescored
        )
    store_trace_rows(db, span, None, rows, configs, rescored)
    update_trace_conversation_metrics(
        db=db, first_root=span, conversation_metrics=conversation_metrics
    )
    settle_after_evaluation(db, span, TraceMetricsSection.CONVERSATION)
    db.commit()
    return True


def _without(
    span: models.Trace, rescored: MetricMatch, written: Collection[WrittenPhase]
) -> Optional[Dict[str, Any]]:
    """The span's ``trace_metrics`` without the ``rescored`` metrics' entries in the phases
    the re-score didn't write on it, a phase left with none dropped; None when nothing
    changes."""
    if not isinstance(span.trace_metrics, dict):
        return None
    kept = dict(span.trace_metrics)
    removed = False
    for section in TraceMetricsSection:
        if (section, span.span_id) in written:
            continue
        metrics = _section_metrics(span, section)
        left = {n: e for n, e in metrics.items() if not rescored.matches(n, e)}
        if len(left) == len(metrics):
            continue
        removed = True
        if left:
            kept[section.value] = {**kept[section.value], METRICS_KEY: left}
        else:
            kept.pop(section.value)
    return kept if removed else None


def remove_stale_results(
    db: Session,
    project_id: Any,
    trace_id: str,
    rescored: MetricMatch,
    written: Collection[WrittenPhase],
) -> None:
    """After every phase of a re-score wrote, drop the ``rescored`` metrics' results from
    the phases it didn't write, rows and span entries, and settle each changed span. Commits.
    """
    roots = root_span_rows(db, project_id, trace_id)
    # One fixed order, so concurrent writers lock the same spans in the same order.
    for root in sorted(roots, key=lambda span: str(span.id)):
        span = lock_span(db, root.id)
        kept = _without(span, rescored, written) if span is not None else None
        if kept is not None:
            span.trace_metrics = kept
            settle_after_removal(db, span)
    keep = [
        None if section is TraceMetricsSection.CONVERSATION else span_id
        for section, span_id in written
    ]
    delete_trace_rows_of_metrics(db, project_id, trace_id, rescored, keep)
    db.commit()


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
