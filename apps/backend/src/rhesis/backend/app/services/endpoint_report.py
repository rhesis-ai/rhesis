"""What an endpoint reports: its capabilities from settings, and what its traces hold."""

import json
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Collection, Optional
from uuid import UUID

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import (
    EndpointTraceTier,
    MappedField,
    SpanType,
    TargetAvailability,
)
from rhesis.backend.app.crud.endpoint import endpoint_by_id, get_endpoint
from rhesis.backend.app.crud.endpoint_report import (
    SpanGroup,
    newest_endpoint_trace_ids,
    reported_keys,
    set_statement_time_limit,
    span_groups,
    statement_time_limit,
)
from rhesis.backend.app.models.enums import EndpointConnectionType
from rhesis.backend.app.schemas.endpoint_report import (
    EndpointCapabilities,
    EndpointReport,
    KindReport,
    NameCount,
    ReportFields,
    TargetReport,
)
from rhesis.backend.app.services.invokers.conversation.tracker import CONVERSATION_FIELD_NAMES
from rhesis.telemetry.attributes import AIAttributes

logger = logging.getLogger(__name__)

# A request that sends the history or the conversation id holds a conversation.
_MULTI_TURN_REQUEST = re.compile(r"\{\{\s*(messages|conversation_id)\b")

#: Connections whose own spans join the trace only through the traceparent header.
_HEADER_PROPAGATED = frozenset({EndpointConnectionType.REST, EndpointConnectionType.WEBSOCKET})


def _is_mapped(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _mapped_fields(response_mapping: dict) -> list[MappedField]:
    mapped = [
        field
        for field in MappedField
        if field is not MappedField.CONVERSATION_ID and _is_mapped(response_mapping.get(field))
    ]
    if any(_is_mapped(response_mapping.get(name)) for name in CONVERSATION_FIELD_NAMES):
        mapped.append(MappedField.CONVERSATION_ID)
    return mapped


def _propagates_trace_context(endpoint: Any) -> bool:
    """``Endpoint.propagates_trace_context`` for a stored endpoint or a response schema."""
    metadata = getattr(endpoint, "endpoint_metadata", None)
    if hasattr(metadata, "model_dump"):
        metadata = metadata.model_dump()
    if isinstance(metadata, dict):
        return metadata.get("propagate_trace_context") is not False
    return True


def endpoint_capabilities(endpoint: Any) -> EndpointCapabilities:
    """What the endpoint can report, from its settings. Takes a stored endpoint or an
    endpoint response schema."""
    response_mapping = getattr(endpoint, "response_mapping", None) or {}
    if not isinstance(response_mapping, dict):
        response_mapping = {}
    mapped = _mapped_fields(response_mapping)
    request_mapping = getattr(endpoint, "request_mapping", None) or {}
    multi_turn = MappedField.CONVERSATION_ID in mapped or bool(
        _MULTI_TURN_REQUEST.search(json.dumps(request_mapping, default=str))
    )
    connection_type = getattr(endpoint, "connection_type", None)
    return EndpointCapabilities(
        tracing=not getattr(endpoint, "disable_tracing", False),
        trace_context=_propagates_trace_context(endpoint),
        connection_type=str(getattr(connection_type, "value", connection_type) or ""),
        mapped=mapped,
        multi_turn=multi_turn,
    )


def gets_traced_spans(capabilities: EndpointCapabilities) -> bool:
    """Whether the endpoint's own spans can reach its traces: tracing is on, and a REST or
    WebSocket endpoint passes trace context on."""
    if not capabilities.tracing:
        return False
    return capabilities.trace_context or capabilities.connection_type not in _HEADER_PROPAGATED


# ---------------------------------------------------------------------------
# What the endpoint's recent traces hold
# ---------------------------------------------------------------------------

#: The report reads at most this many of the endpoint's newest traces.
REPORT_TRACE_LIMIT = 100
#: The report's statements share this much time; past it the report comes back partial.
REPORT_TIME_LIMIT_MS = 2000
MAX_NAMES_PER_KIND = 20
MAX_REPORTED_KEYS = 50
DEFAULT_REPORT_DAYS = 7
MAX_REPORT_DAYS = 30
#: Postgres's code for a statement cancelled by ``statement_timeout``.
_QUERY_CANCELED = "57014"


def query_cancelled(error: OperationalError) -> bool:
    return getattr(error.orig, "sqlstate", None) == _QUERY_CANCELED


class _OutOfTime(Exception):
    """The report's shared deadline passed between two statements."""


class _Deadline:
    """One time budget for all of a report's statements: each gets only what is left."""

    def __init__(self, milliseconds: int):
        self.ends = time.monotonic() + milliseconds / 1000

    def left_ms(self) -> int:
        left = int((self.ends - time.monotonic()) * 1000)
        if left <= 0:
            raise _OutOfTime
        return left


def _preset_targets() -> dict[str, str]:
    """Span kind to the preset target judging it one by one; empty on a core install."""
    try:
        from rhesis.sdk.metrics.targets import TARGETS
    except ImportError:
        return {}
    return {preset.span_kind: kind.value for kind, preset in TARGETS.items() if preset.span_kind}


def _share(part: int, whole: int) -> float:
    return round(part / whole, 3) if whole else 0.0


def _kind_report(kind: str, groups: list[SpanGroup], target: Optional[str]) -> KindReport:
    spans = sum(group.spans for group in groups)
    traces = {trace_id for group in groups for trace_id in group.trace_ids}
    model_call = kind == SpanType.LLM_INVOKE
    names = sorted(groups, key=lambda group: (-group.spans, group.name))[:MAX_NAMES_PER_KIND]
    report = KindReport(
        kind=kind,
        target=target,
        spans=spans,
        traces=len(traces),
        reported_share=_share(sum(group.reported for group in groups), spans),
        timed_share=_share(sum(group.timed for group in groups), spans),
        token_share=_share(sum(g.with_tokens for g in groups), spans) if model_call else None,
        cost_share=_share(sum(g.with_cost for g in groups), spans) if model_call else None,
        names=[NameCount(name=group.name, count=group.spans) for group in names],
    )
    report._all_names = {group.name for group in groups}
    report._recorded_names = {group.name for group in groups if group.timed}
    report._recorded_traces = len({t for group in groups for t in group.recorded_trace_ids})
    return report


def _tier(report: EndpointReport, recorded: bool) -> EndpointTraceTier:
    """``recorded``: a span beyond the call that the endpoint recorded itself. Counted, not
    read from ``timed_share``, which is rounded and can show 0 for one span in thousands."""
    if recorded:
        return EndpointTraceTier.TRACED
    # Cut short, what wasn't read could have held more.
    if report.partial:
        return EndpointTraceTier.UNKNOWN
    if not report.traces:
        return EndpointTraceTier.NONE
    if report.kinds or report.reported_keys:
        return EndpointTraceTier.REPORTED
    return EndpointTraceTier.INVOCATION


def _fill(report: EndpointReport, groups: list[SpanGroup], keys: list[str]) -> EndpointReport:
    by_kind: dict[str, list[SpanGroup]] = defaultdict(list)
    for group in groups:
        by_kind[group.kind].append(group)
    # The invocation span is in every trace, with timing and status; the kinds and fields
    # are what else the trace holds.
    by_kind.pop(AIAttributes.OPERATION_ENDPOINT_INVOKE, None)
    targets = _preset_targets()
    kinds = [_kind_report(kind, members, targets.get(kind)) for kind, members in by_kind.items()]
    report.kinds = sorted(kinds, key=lambda kind: (-kind.spans, kind.kind))
    others = [group for members in by_kind.values() for group in members]
    report.fields = ReportFields(
        duration=any(group.timed for group in others),
        status=any(group.with_status for group in others),
        tokens=any(group.with_tokens for group in others),
        cost=any(group.with_cost for group in others),
    )
    report.reported_keys = keys
    report.tier = _tier(report, any(group.timed for group in others))
    return report


def endpoint_report(db: Session, endpoint: Any, days: int = DEFAULT_REPORT_DAYS) -> EndpointReport:
    """What the endpoint's newest traces of the last ``days`` days hold. Computed on each
    request, with one time limit its statements share: past it, the report holds what was
    read so far and says ``partial``."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    report = EndpointReport(endpoint_id=endpoint.id, since=since)
    scope = (endpoint.organization_id, endpoint.project_id)
    groups: list[SpanGroup] = []
    keys: list[str] = []
    deadline = _Deadline(REPORT_TIME_LIMIT_MS)
    try:
        # In a savepoint, so a cancelled statement leaves the request's transaction usable.
        with statement_time_limit(db, deadline.left_ms()):
            trace_ids = newest_endpoint_trace_ids(
                db, *scope, endpoint.id, since, REPORT_TRACE_LIMIT
            )
            report.traces = len(trace_ids)
            set_statement_time_limit(db, deadline.left_ms())
            groups = span_groups(db, *scope, trace_ids)
            set_statement_time_limit(db, deadline.left_ms())
            keys = reported_keys(db, *scope, trace_ids, MAX_REPORTED_KEYS)
    except (OperationalError, _OutOfTime) as error:
        if isinstance(error, OperationalError) and not query_cancelled(error):
            raise
        logger.warning("endpoint_report.partial", extra={"endpoint_id": str(endpoint.id)})
        report.partial = True
    return _fill(report, groups, keys)


# ---------------------------------------------------------------------------
# Which targets an endpoint can give
# ---------------------------------------------------------------------------

_CONVERSATION_HINT = (
    "Map a conversation id in the response mapping, or send the message history in the "
    "request mapping."
)


CONTRADICTION_HINT = (
    "Its conditions on kind or name allow no value at all, so it matches no span. "
    "Use in to allow several."
)


class TargetNotPossible(ValueError):
    """The endpoint's settings rule the target out; the message says why and what to do."""


def _choice_values(target: Any, field: str) -> Optional[frozenset[str]]:
    """The values the ``==`` and ``in`` conditions on ``field`` allow in the target's span
    form (``Target.expand``); None when it has none."""
    from rhesis.sdk.metrics.conditions import CHOICE_OPS

    values: Optional[set[str]] = None
    for condition in target.expand().where or ():
        if condition.field != field or condition.op not in CHOICE_OPS:
            continue
        value = condition.value
        taken = {str(item) for item in (value if isinstance(value, list) else [value])}
        # Every condition must hold, so two on one field leave what both allow.
        values = taken if values is None else values & taken
    return frozenset(values) if values is not None else None


def required_span_kinds(target: Any) -> Optional[frozenset[str]]:
    """The span kinds a target judges one by one, read from the ``kind`` conditions of its
    span form (``Target.expand``). None for a target judged on the whole trace (a turn, the
    conversation, the run); an empty set for a span target with no kind condition, which
    a span of any kind can meet."""
    from rhesis.sdk.metrics.conditions import SpecialField
    from rhesis.sdk.metrics.targets import PER_SPAN

    if target.on not in PER_SPAN:
        return None
    return _choice_values(target, SpecialField.KIND) or frozenset()


def required_span_names(target: Any) -> Optional[frozenset[str]]:
    """The names a per-span target keeps (its ``name``, or ``name`` conditions); None when
    any name will do."""
    from rhesis.sdk.metrics.conditions import SpecialField

    return _choice_values(target, SpecialField.NAME)


def contradicts(target: Any) -> bool:
    """Whether the target's ``kind`` or ``name`` conditions allow no value at all (``kind ==
    tool.invoke`` and ``kind == retrieval``), so it can match no span."""
    from rhesis.sdk.metrics.conditions import SpecialField

    return any(
        _choice_values(target, field) == frozenset()
        for field in (SpecialField.KIND, SpecialField.NAME)
    )


def mapping_fields(target: Any) -> frozenset[str]:
    """The response mapping fields that report spans the target judges: those of the presets
    for its kinds, or of every preset when any kind will do. Empty for a target that can
    match nothing."""
    from rhesis.sdk.metrics.targets import TARGETS

    if contradicts(target):
        return frozenset()
    kinds = required_span_kinds(target) or frozenset()
    return frozenset(
        preset.mapping_field.value
        for preset in TARGETS.values()
        if preset.span_kind and preset.mapping_field and (not kinds or preset.span_kind in kinds)
    )


def _traced_fix(capabilities: EndpointCapabilities) -> str:
    if not capabilities.tracing:
        return "turn on tracing"
    return "turn on trace context, so the endpoint's own spans join its traces"


def _not_possible_hint(capabilities: EndpointCapabilities, target: Any) -> Optional[str]:
    """How to make the target possible, or None when the settings allow it."""
    from rhesis.sdk.metrics.targets import TargetKind

    if target.on is TargetKind.CONVERSATION:
        return None if capabilities.multi_turn else _CONVERSATION_HINT
    if required_span_kinds(target) is None or gets_traced_spans(capabilities):
        return None
    fields = sorted(mapping_fields(target))
    if not fields:
        fix = _traced_fix(capabilities)
        return f"{fix[0].upper()}{fix[1:]}."
    if any(field in capabilities.mapped for field in fields):
        return None
    return f"Map {' or '.join(fields)} in the response mapping, or {_traced_fix(capabilities)}."


def _judgeable(kind: KindReport, recorded_only: bool) -> tuple[set, int]:
    """The names seen of a kind, and the traces holding it. With ``recorded_only``, only
    spans the endpoint recorded count. A report built without its private counts (from
    stored JSON) falls back to the public fields."""
    if kind._all_names:
        if recorded_only:
            return kind._recorded_names, kind._recorded_traces
        return kind._all_names, kind.traces
    names = {name.name for name in kind.names}
    if recorded_only and not kind.timed_share:
        return set(), 0
    return names, kind.traces


def _seen_traces(report: Optional[EndpointReport], target: Any) -> int:
    """Traces holding spans ``target`` can judge; 0 when the report has none.

    A target no mapping field reports (a model call, an agent, a guardrail check) counts only
    spans the endpoint recorded: a reported model call holds token counts and nothing to
    judge. Kinds and names are checked; a span target's other conditions aren't, since the
    report holds no attribute values."""
    kinds = required_span_kinds(target) or frozenset()
    wanted = required_span_names(target)
    recorded_only = not mapping_fields(target)
    traces = 0
    for kind in report.kinds if report else []:
        if kinds and kind.kind not in kinds:
            continue
        names, seen = _judgeable(kind, recorded_only)
        if wanted is None or wanted & names:
            traces = max(traces, seen)
    return traces


def target_availability(
    capabilities: EndpointCapabilities,
    report: Optional[EndpointReport],
    target: Any,
    seen_traces: Optional[int] = None,
) -> TargetReport:
    """Whether the endpoint can give ``target`` (an SDK ``Target``) something to judge.

    Only the endpoint's settings make a target ``not_possible``, or conditions that allow no
    kind or name. A whole-trace target is ``seen`` when the report has any trace, since every
    call gives a turn and a run; a per-span one when the report found spans it can judge
    (with its name, when it has one). ``seen_traces``, when the caller counted the traces the
    target matches (a turn's ``where`` included), is used instead of reading the report.
    """
    on = target.on.value
    hint = CONTRADICTION_HINT if contradicts(target) else _not_possible_hint(capabilities, target)
    if hint is not None:
        return TargetReport(on=on, availability=TargetAvailability.NOT_POSSIBLE, hint=hint)
    per_span = required_span_kinds(target) is not None
    if not per_span and seen_traces is None:
        seen_traces = report.traces if report else 0
    traces = _seen_traces(report, target) if seen_traces is None else seen_traces
    if not traces:
        hint = target.hint if per_span else None
        return TargetReport(on=on, availability=TargetAvailability.NOT_SEEN, hint=hint)
    return TargetReport(on=on, availability=TargetAvailability.SEEN, traces=traces)


def with_targets(report: EndpointReport, capabilities: EndpointCapabilities) -> EndpointReport:
    """The report with every preset target's availability; unchanged on a core install."""
    try:
        from rhesis.sdk.metrics.targets import TARGETS, Target
    except ImportError:
        return report
    report.targets = [
        target_availability(capabilities, report, Target(on=kind)) for kind in TARGETS
    ]
    return report


def unreported_targets(endpoint: Any) -> dict[str, str]:
    """The per-span preset targets the endpoint's settings rule out, each with the hint that
    makes it possible. Read from settings alone; empty on a core install."""
    try:
        from rhesis.sdk.metrics.targets import TARGETS, Target
    except ImportError:
        return {}
    capabilities = endpoint_capabilities(endpoint)
    hints = {
        kind.value: _not_possible_hint(capabilities, Target(on=kind))
        for kind, preset in TARGETS.items()
        if preset.span_kind
    }
    return {kind: hint for kind, hint in hints.items() if hint is not None}


def unreported_targets_of(db: Session, endpoint_id: Any, organization_id: str) -> dict[str, str]:
    """``unreported_targets`` of an endpoint read by id; empty when it can't be read, so a
    run still evaluates as it did before."""
    try:
        endpoint = endpoint_by_id(db, endpoint_id, organization_id)
        return unreported_targets(endpoint) if endpoint else {}
    except Exception as e:
        logger.warning(f"Could not read what endpoint {endpoint_id} reports: {e}")
        return {}


def full_endpoint_report(db: Session, endpoint: Any, days: int = DEFAULT_REPORT_DAYS):
    """The report with its targets."""
    return with_targets(endpoint_report(db, endpoint, days), endpoint_capabilities(endpoint))


# ---------------------------------------------------------------------------
# Checking a metric's target against an endpoint
# ---------------------------------------------------------------------------


def _plural(target: Any) -> str:
    return target.preset.noun[1] or target.preset.label.lower()


def _no_spans_reason(capabilities: EndpointCapabilities) -> str:
    if not capabilities.tracing:
        return "its tracing is off"
    return "it sends no trace context, so its own spans can't join its traces"


def _not_possible_reason(capabilities: EndpointCapabilities, target: Any) -> str:
    from rhesis.sdk.metrics.targets import TargetKind

    if target.on is TargetKind.CONVERSATION:
        return "it can't hold a conversation"
    if contradicts(target):
        return "no span can meet its conditions"
    fields = sorted(mapping_fields(target))
    if not fields:
        return _no_spans_reason(capabilities)
    return f"it maps no {' or '.join(fields)} and {_no_spans_reason(capabilities)}"


def _choices(report: EndpointReport, supported: Optional[Collection[str]]) -> str:
    """The targets the endpoint can give, of those the metric can take (all when unknown)."""
    from rhesis.sdk.metrics.targets import TARGETS, TargetKind

    described = []
    for entry in report.targets:
        if entry.availability is TargetAvailability.NOT_POSSIBLE:
            continue
        if supported is not None and entry.on not in supported:
            continue
        target = TARGETS[TargetKind(entry.on)]
        label = target.label
        if target.span_kind and entry.availability is TargetAvailability.SEEN:
            label += f" (seen in {entry.traces} of {report.traces} traces)"
        elif target.span_kind:
            label += " (not seen yet)"
        described.append(label)
    return ", ".join(described) or "none"


def not_possible_message(
    endpoint_name: str,
    capabilities: EndpointCapabilities,
    report: EndpointReport,
    target: Any,
    entry: TargetReport,
    supported: Optional[Collection[str]] = None,
) -> str:
    hint = entry.hint or ""
    return (
        f"{target.preset.label} can't be judged on {endpoint_name}: "
        f"{_not_possible_reason(capabilities, target)}. "
        f"Targets it can take: {_choices(report, supported)}. "
        f"To judge {_plural(target)}, {hint[:1].lower()}{hint[1:]}"
    )


def not_seen_message(endpoint_name: str, report: EndpointReport, target: Any) -> str:
    what = _plural(target)
    names = required_span_names(target)
    if names:
        what = f"{what} named {' or '.join(sorted(names))}"
    days = (datetime.now(timezone.utc) - report.since).days or 1
    if report.partial:
        return (
            f"Reading the recent traces of {endpoint_name} took too long, so whether it "
            f"reports {what} isn't known yet."
        )
    return (
        f"No {what} were seen on {endpoint_name} in the last {days} days, so "
        f"{target.preset.label} may find nothing to judge there. {target.hint}"
    )


def check_target_on_endpoint(
    endpoint: Any,
    target_config: Any,
    load_report: Callable[[], EndpointReport],
    supported: Optional[Collection[str]] = None,
) -> list[str]:
    """Warnings for a metric judging ``target_config`` on ``endpoint``. Raises
    ``TargetNotPossible`` when the endpoint's settings rule the target out, naming the
    targets of ``supported`` (the metric's) the endpoint can give. No check on a core
    install, or for a metric without a target.

    Needs no session: ``load_report`` returns the endpoint's report, and is called only
    when the target needs it, so a caller checking several metrics can read it once."""
    try:
        from rhesis.sdk.metrics.targets import Target
    except ImportError:
        return []
    if target_config is None:
        return []
    target = Target.coerce(target_config)
    capabilities = endpoint_capabilities(endpoint)
    hint = _not_possible_hint(capabilities, target)
    if hint is None and required_span_kinds(target) is None:
        return []
    report = load_report()
    entry = target_availability(capabilities, report, target)
    if entry.availability is TargetAvailability.NOT_POSSIBLE:
        raise TargetNotPossible(
            not_possible_message(endpoint.name, capabilities, report, target, entry, supported)
        )
    if (
        entry.availability is TargetAvailability.NOT_SEEN
        and required_span_kinds(target) is not None
    ):
        return [not_seen_message(endpoint.name, report, target)]
    return []


def _step_patterns() -> dict[Any, re.Pattern]:
    from rhesis.sdk.metrics.targets import TargetKind

    # Only words a reply-level judge wouldn't use: a criterion naming them reads the step.
    return {
        TargetKind.TOOL_CALL: re.compile(
            r"\btool[\s_-]?calls?\b|\btool(?:'s)? (?:arguments?|inputs?|outputs?|results?)\b",
            re.IGNORECASE,
        ),
        TargetKind.RETRIEVAL: re.compile(r"\bretriev(?:al|als|ed|es?)\b", re.IGNORECASE),
    }


def steps_named(*texts: Optional[str]) -> list[Any]:
    """The step kinds (``TargetKind``) the criteria texts plainly read, such as tool calls."""
    text = "\n".join(t for t in texts if t)
    return [kind for kind, pattern in _step_patterns().items() if pattern.search(text)]


def check_criteria_steps(
    endpoint: Any,
    target_config: Any,
    steps: Collection[Any],
    load_report: Callable[[], EndpointReport],
) -> None:
    """Raises ``TargetNotPossible`` when a metric judging the turn, the conversation or the
    run reads a step (``steps``) the endpoint can't report. Such a metric would judge the
    reply in place of the step, and look like it covers the request."""
    try:
        from rhesis.sdk.metrics.targets import PER_SPAN, Target, TargetKind
    except ImportError:
        return
    try:
        target = Target.coerce(target_config) if target_config else Target(on=TargetKind.TURN)
    except ValueError:  # unreadable here; saving it says why
        return
    if target.on in PER_SPAN:
        return
    capabilities = endpoint_capabilities(endpoint)
    for step in steps:
        step_target = Target(on=step)
        if _not_possible_hint(capabilities, step_target) is None:
            continue
        entry = target_availability(capabilities, load_report(), step_target)
        if entry.availability is not TargetAvailability.NOT_POSSIBLE:
            continue
        hint = entry.hint or ""
        raise TargetNotPossible(
            f"The criteria read {_plural(step_target)}, and {endpoint.name} can't report "
            f"them: {_not_possible_reason(capabilities, step_target)}. Judged on "
            f"{target.preset.label.lower()}, the metric would judge the reply instead. "
            f"To judge {_plural(step_target)}, {hint[:1].lower()}{hint[1:]}"
        )


def metric_target_warnings(
    db: Session,
    endpoint_id: Optional[UUID],
    organization_id: str,
    user_id: str,
    target_config: Any,
    supported: Optional[Collection[str]] = None,
    criteria: Collection[Optional[str]] = (),
) -> list[str]:
    """``check_target_on_endpoint`` and ``check_criteria_steps`` (over the ``criteria``
    texts) for a metric saved with an ``endpoint_id``; none without one. Raises
    ``LookupError`` for an endpoint the caller can't see."""
    if endpoint_id is None:
        return []
    endpoint = find_endpoint(db, endpoint_id, organization_id, user_id)
    reports: list[EndpointReport] = []

    def load_report() -> EndpointReport:
        if not reports:
            reports.append(full_endpoint_report(db, endpoint))
        return reports[0]

    warnings = check_target_on_endpoint(endpoint, target_config, load_report, supported)
    check_criteria_steps(endpoint, target_config, steps_named(*criteria), load_report)
    return warnings


def find_endpoint(db: Session, endpoint_id: UUID, organization_id: str, user_id: str) -> Any:
    """The endpoint, or ``LookupError`` when the caller can't see it."""
    endpoint = get_endpoint(db, endpoint_id, organization_id, user_id)
    if endpoint is None:
        raise LookupError("Endpoint not found")
    return endpoint
