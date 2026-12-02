"""The trace list's rows, built the same way for the traces list and a test run's traces."""

from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from rhesis.telemetry.constants import ConversationContext
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import ENDPOINT_ID_SPAN_ATTRIBUTE, AISpanAttributes
from rhesis.backend.app.crud.endpoint import endpoint_by_id, endpoint_names_by_id
from rhesis.backend.app.crud.telemetry import TraceRow
from rhesis.backend.app.schemas.telemetry import StatusCode, TraceSummary
from rhesis.backend.app.services.telemetry.token_totals import trace_summary_usage
from rhesis.backend.app.services.telemetry.trace_metrics_cache import conversation_due_times

_CONVERSATION_INPUT = ConversationContext.SpanAttributes.CONVERSATION_INPUT


def first_root_outcome(first_root: Optional[models.Trace]) -> Dict[str, Any]:
    """A trace's verdict and annotation fields, read from its first root. A trace with no
    root span has none, so the response defaults stand."""
    if first_root is None:
        return {}
    status_row = first_root.trace_metrics_status
    return {
        "trace_metrics_status": status_row.name if status_row else None,
        "execution": first_root.execution,
        "verdict": first_root.verdict,
        "last_annotation": first_root.last_annotation,
        "matches_annotation": first_root.matches_annotation,
    }


def _named_endpoint_id(span: Optional[models.Trace]) -> Optional[UUID]:
    """The endpoint a root span names in its attributes (an ``@endpoint`` call, or one the
    platform invoked), or None."""
    raw = (span.attributes or {}).get(ENDPOINT_ID_SPAN_ATTRIBUTE) if span is not None else None
    try:
        return UUID(str(raw)) if raw else None
    except ValueError:
        return None


def named_endpoint(db: Session, span: Optional[models.Trace]) -> Optional[models.Endpoint]:
    """The endpoint a root span names, when the caller can see it."""
    endpoint_id = _named_endpoint_id(span)
    if endpoint_id is None:
        return None
    return endpoint_by_id(db, endpoint_id)


def _tested_endpoint(trace: models.Trace) -> Optional[models.Endpoint]:
    result = trace.test_result
    configuration = result.test_configuration if result else None
    return configuration.endpoint if configuration else None


def endpoint_names(db: Session, rows: List[TraceRow]) -> Dict[UUID, str]:
    """The names of the endpoints the rows' root spans name, read in one query. The
    session's scope keeps endpoints the caller can't see out."""
    ids = {
        endpoint_id
        for row in rows
        for endpoint_id in (_named_endpoint_id(row.trace), _named_endpoint_id(row.first_root))
        if endpoint_id is not None
    }
    return endpoint_names_by_id(db, ids)


def _endpoint(row: TraceRow, names: Dict[UUID, str]) -> Tuple[Optional[str], Optional[str]]:
    """The endpoint a trace belongs to: the one its test ran against, else the one its root
    span names."""
    tested = _tested_endpoint(row.trace)
    if tested is not None:
        return str(tested.id), tested.name
    for span in (row.trace, row.first_root):
        endpoint_id = _named_endpoint_id(span)
        if endpoint_id in names:
            return str(endpoint_id), names[endpoint_id]
    return None, None


def trace_summary(row: TraceRow, names: Dict[UUID, str]) -> TraceSummary:
    """One list row. ``names`` is ``endpoint_names`` of the page's rows."""
    trace = row.trace
    first_root = row.first_root
    attributes = trace.attributes if isinstance(trace.attributes, dict) else {}
    raw_input = attributes.get(_CONVERSATION_INPUT)
    agent_name = attributes.get(AISpanAttributes.AGENT_NAME)
    endpoint_id, endpoint_name = _endpoint(row, names)
    conversation_id = trace.conversation_id or (first_root.conversation_id if first_root else None)
    return TraceSummary(
        trace_id=trace.trace_id,
        project_id=str(trace.project_id),
        environment=trace.environment,
        conversation_id=conversation_id,
        conversation_input=str(raw_input) if raw_input is not None else None,
        start_time=trace.start_time,
        duration_ms=trace.duration_ms or 0.0,
        span_count=row.span_count,
        root_operation=trace.span_name,
        agent_name=str(agent_name) if agent_name else None,
        status_code=trace.status_code,
        test_run_id=str(trace.test_run_id) if trace.test_run_id else None,
        test_result_id=str(trace.test_result_id) if trace.test_result_id else None,
        test_id=str(trace.test_id) if trace.test_id else None,
        endpoint_id=endpoint_id,
        endpoint_name=endpoint_name,
        **trace_summary_usage(trace.enriched_data, row.llm_tokens),
        has_errors=trace.status_code == StatusCode.ERROR.value,
        **first_root_outcome(first_root),
        has_annotations=bool(first_root and first_root.annotations),
        tags_count=row.tags_count,
        comments_count=row.comments_count,
    )


def trace_summaries(db: Session, rows: List[TraceRow]) -> List[TraceSummary]:
    names = endpoint_names(db, rows)
    summaries = [trace_summary(row, names) for row in rows]
    waiting = conversation_due_times(
        [
            (str(row.trace.organization_id), summary.project_id, summary.trace_id)
            for row, summary in zip(rows, summaries, strict=True)
            if summary.conversation_id
        ]
    )
    for summary in summaries:
        summary.conversation_quiet_until = waiting.get(summary.trace_id)
    return summaries
