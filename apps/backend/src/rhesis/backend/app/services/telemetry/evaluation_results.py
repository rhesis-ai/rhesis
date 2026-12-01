"""Store one production evaluation's results and the span's verdict, in one transaction.

The span row is locked first, so a turn and a conversation evaluation of the same first
root take turns: the later one derives the verdict from both stored sections, never from
a copy read before the other committed.
"""

import logging
from typing import Any, Dict, Iterable, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TRACE_SKIPPED_STATUS, EntityType, TraceMetricsSection
from rhesis.backend.app.crud.telemetry import (
    lock_span,
    require_first_root,
    update_trace_conversation_metrics,
    update_trace_turn_metrics,
)
from rhesis.backend.app.services.annotation_override.trace import settle_after_evaluation
from rhesis.backend.app.services.metric_results import store_trace_rows
from rhesis.backend.app.utils.crud_utils import get_or_create_status

logger = logging.getLogger(__name__)


def _locked(db: Session, span: models.Trace) -> Optional[models.Trace]:
    locked = lock_span(db, span.id)
    if locked is None:
        logger.warning(f"Span {span.id} of trace {span.trace_id} is gone; results not stored")
    return locked


def record_turn_results(
    db: Session, root_span: models.Trace, turn_metrics: Dict[str, Any], configs: Iterable[Any]
) -> bool:
    """Store a turn's results on its root span and settle its verdict. False if the span
    no longer exists."""
    span = _locked(db, root_span)
    if span is None:
        db.rollback()
        return False
    store_trace_rows(db, span, span.span_id, turn_metrics["metrics"], configs)
    update_trace_turn_metrics(db, span_id=str(span.id), turn_metrics=turn_metrics)
    settle_after_evaluation(db, span, TraceMetricsSection.TURN)
    db.commit()
    return True


def record_conversation_results(
    db: Session,
    first_root: models.Trace,
    conversation_metrics: Dict[str, Any],
    configs: Iterable[Any],
) -> bool:
    """Store a conversation's results on the trace's first root and settle its verdict.
    False if the span no longer exists; NotFirstRootError, writing nothing, if it isn't
    the trace's first root."""
    span = _locked(db, first_root)
    if span is None:
        db.rollback()
        return False
    # Before any row is written: a root that arrived late may be first now, and writing
    # under the wrong one would also wait on the real one's lock.
    require_first_root(db, span)
    store_trace_rows(db, span, None, conversation_metrics["metrics"], configs)
    update_trace_conversation_metrics(
        db=db, first_root=span, conversation_metrics=conversation_metrics
    )
    settle_after_evaluation(db, span, TraceMetricsSection.CONVERSATION)
    db.commit()
    return True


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
