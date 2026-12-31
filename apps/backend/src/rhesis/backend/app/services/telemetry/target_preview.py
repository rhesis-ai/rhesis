"""What a metric's target picks in a project's latest traces, before the metric runs.

The traces are built as evaluation builds them and matched with the SDK's ``Target.select``,
so the preview counts exactly the units a metric would be run on.
"""

import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.crud.endpoint_report import newest_endpoint_trace_ids
from rhesis.backend.app.crud.telemetry import (
    RECENT_TRACE_DAYS,
    load_trace_spans,
    recent_trace_ids,
)
from rhesis.backend.app.schemas.metric import TargetPreview, TargetPreviewSample
from rhesis.backend.app.services.telemetry.evaluation_trace import stored_trace
from rhesis.backend.app.services.telemetry.target_estimate import (
    EstimatedMetric,
    estimate,
    judged_units,
)
from rhesis.sdk.entities.trace import Span, Trace
from rhesis.sdk.metrics.arguments import judged_input_output
from rhesis.sdk.metrics.conditions import span_status, text
from rhesis.sdk.metrics.targets import Target, TargetKind, Unit
from rhesis.sdk.telemetry.reported_spans import REPORTED, SOURCE_ATTRIBUTE

#: Units shown as examples, and how much of each one's input and output.
PREVIEW_SAMPLES = 5
PREVIEW_TEXT_LIMIT = 500
_CUT_MARK = "…"
#: Matching stops once this many seconds have passed, and the preview says it is partial: a
#: regular expression is matched in Python, which has no time limit of its own.
PREVIEW_TIME_BUDGET_S = 5.0


def _cut(value: Any) -> Optional[str]:
    if value is None:
        return None
    shown = text(value)
    if len(shown) <= PREVIEW_TEXT_LIMIT:
        return shown
    return shown[: PREVIEW_TEXT_LIMIT - len(_CUT_MARK)] + _CUT_MARK


def unit_sample(trace: Trace, unit: Unit) -> TargetPreviewSample:
    """A unit as an example. A unit of the whole trace (the conversation, the run) has no span
    of its own: it shows the trace's first root, and the input and output a metric would read."""
    span: Optional[Span] = unit.span
    if span is None:
        span = trace.root_spans[0] if trace.root_spans else None
        unit_input, unit_output = judged_input_output(trace)
    else:
        unit_input, unit_output = unit.input, unit.output
    return TargetPreviewSample(
        trace_id=trace.trace_id,
        span_id=span.span_id if span else None,
        name=unit.name or (span.span_name if span else None),
        input=_cut(unit_input),
        output=_cut(unit_output),
        duration_ms=span.duration_ms if span else None,
        status=span_status(span.status_code).value if span else None,
        kind=span.kind if span else None,
        reported=span is not None and span.attributes.get(SOURCE_ATTRIBUTE) == REPORTED,
    )


def matching_units_of(target: Target, trace: Optional[Trace]) -> List[Unit]:
    """What evaluation judges in ``trace``: a conversation target runs only on a trace that
    is a conversation (the evaluator checks before it runs the metric), else it's not
    applicable."""
    if trace is None:
        return []
    if target.on is TargetKind.CONVERSATION and not trace.is_conversation:
        return []
    return target.select(trace)


def _rows_by_trace(rows: Sequence[Any]) -> Dict[str, List[Any]]:
    grouped: Dict[str, List[Any]] = defaultdict(list)
    for row in rows:
        grouped[row.trace_id].append(row)
    return grouped


def _trace_ids(
    db: Session,
    project_id: str,
    traces: int,
    organization_id: Optional[str],
    endpoint_id: Optional[UUID],
) -> List[str]:
    """The ids of the latest ``traces`` traces of the project, or of one of its endpoints."""
    if endpoint_id is None:
        return recent_trace_ids(db, project_id, traces)
    if organization_id is None:
        raise ValueError("Reading an endpoint's traces needs its organization")
    since = datetime.now(timezone.utc) - timedelta(days=RECENT_TRACE_DAYS)
    return newest_endpoint_trace_ids(
        db, UUID(str(organization_id)), UUID(str(project_id)), endpoint_id, since, traces
    )


def recent_traces(
    db: Session,
    project_id: str,
    traces: int,
    organization_id: Optional[str] = None,
    endpoint_id: Optional[UUID] = None,
) -> List[Optional[Trace]]:
    """The project's ``traces`` latest traces, or with ``endpoint_id`` that endpoint's, built
    as evaluation builds them: one query for their ids, one for all their spans. None for a
    trace with no span rows. ``db`` must be scoped to the project, so RLS lets its rows
    through."""
    trace_ids = _trace_ids(db, project_id, traces, organization_id, endpoint_id)
    rows = _rows_by_trace(load_trace_spans(db, trace_ids, project_id))
    return [stored_trace(trace_id, project_id, rows.get(trace_id, ())) for trace_id in trace_ids]


def preview_target(
    db: Session,
    project_id: str,
    target: Target,
    traces: int,
    metric: Optional[EstimatedMetric] = None,
    organization_id: Optional[str] = None,
    endpoint_id: Optional[UUID] = None,
) -> TargetPreview:
    """Match ``target`` on the project's ``traces`` latest traces, or with ``endpoint_id``
    that endpoint's. With ``metric``, it also estimates what judging them would take."""
    read = recent_traces(db, project_id, traces, organization_id, endpoint_id)
    return preview_on(read, target, metric)


def preview_on(
    traces: Sequence[Optional[Trace]], target: Target, metric: Optional[EstimatedMetric] = None
) -> TargetPreview:
    """Match ``target`` on ``traces``; a None trace counts as read and not applicable. Past
    ``PREVIEW_TIME_BUDGET_S`` it stops and counts the traces read so far (``partial``)."""
    matching_traces = units = read = 0
    samples: List[TargetPreviewSample] = []
    judged: List[List[Unit]] = []
    capped_traces = 0
    deadline = time.monotonic() + PREVIEW_TIME_BUDGET_S
    for trace in traces:
        # Checked between traces: one trace is always read whole.
        if read and time.monotonic() > deadline:
            break
        read += 1
        picked = matching_units_of(target, trace)
        if metric is not None:
            kept, capped = judged_units(trace, target, picked)
            judged.append(kept)
            capped_traces += capped
        if not picked:
            continue
        matching_traces += 1
        units += len(picked)
        samples += [unit_sample(trace, unit) for unit in picked[: PREVIEW_SAMPLES - len(samples)]]
    return TargetPreview(
        traces=read,
        partial=read < len(traces),
        matching_traces=matching_traces,
        units=units,
        not_applicable_traces=read - matching_traces,
        samples=samples,
        # The pass rule comes on its own, so the app says it once.
        target_summary=target.describe(pass_rule=False),
        target_summary_short=target.describe(short=True, pass_rule=False),
        pass_rule_summary=target.describe_pass_rule(),
        suggested_name=target.suggested_name(),
        estimate=estimate(metric, target, judged, capped_traces) if metric else None,
    )
