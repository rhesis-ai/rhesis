"""What an endpoint reports: its capabilities from settings, and what its traces hold."""

import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional
from uuid import UUID

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import (
    EndpointTraceTier,
    MappedField,
    SpanType,
    TargetAvailability,
)
from rhesis.backend.app.crud.endpoint import get_endpoint
from rhesis.backend.app.crud.endpoint_report import (
    SpanGroup,
    newest_endpoint_trace_ids,
    reported_keys,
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
#: Statements past this are cancelled, and the report comes back partial.
REPORT_TIME_LIMIT_MS = 2000
MAX_NAMES_PER_KIND = 20
MAX_REPORTED_KEYS = 50
DEFAULT_REPORT_DAYS = 7
MAX_REPORT_DAYS = 30
#: Postgres's code for a statement cancelled by ``statement_timeout``.
_QUERY_CANCELED = "57014"


def _cancelled(error: OperationalError) -> bool:
    return getattr(error.orig, "sqlstate", None) == _QUERY_CANCELED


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
    return KindReport(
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


def _tier(kinds: list[KindReport], keys: list[str], traces: int) -> EndpointTraceTier:
    if not traces:
        return EndpointTraceTier.NONE
    if any(kind.timed_share > 0 for kind in kinds):
        return EndpointTraceTier.TRACED
    if kinds or keys:
        return EndpointTraceTier.REPORTED
    return EndpointTraceTier.INVOCATION


def _fill(report: EndpointReport, groups: list[SpanGroup], keys: list[str]) -> EndpointReport:
    by_kind: dict[str, list[SpanGroup]] = defaultdict(list)
    for group in groups:
        by_kind[group.kind].append(group)
    targets = _preset_targets()
    # The invocation span is in every trace; the kinds are what else the trace holds.
    kinds = [
        _kind_report(kind, members, targets.get(kind))
        for kind, members in by_kind.items()
        if kind != AIAttributes.OPERATION_ENDPOINT_INVOKE
    ]
    report.kinds = sorted(kinds, key=lambda kind: (-kind.spans, kind.kind))
    report.fields = ReportFields(
        duration=any(group.timed for group in groups),
        status=any(group.with_status for group in groups),
        tokens=any(group.with_tokens for group in groups),
        cost=any(group.with_cost for group in groups),
    )
    report.reported_keys = keys
    report.tier = _tier(report.kinds, keys, report.traces)
    return report


def endpoint_report(db: Session, endpoint: Any, days: int = DEFAULT_REPORT_DAYS) -> EndpointReport:
    """What the endpoint's newest traces of the last ``days`` days hold. Computed on each
    request, under a statement time limit: past it, the report holds what was read so far
    and says ``partial``."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    report = EndpointReport(endpoint_id=endpoint.id, since=since)
    scope = (endpoint.organization_id, endpoint.project_id)
    groups: list[SpanGroup] = []
    keys: list[str] = []
    try:
        # In a savepoint, so a cancelled statement leaves the request's transaction usable.
        with db.begin_nested(), statement_time_limit(db, REPORT_TIME_LIMIT_MS):
            trace_ids = newest_endpoint_trace_ids(
                db, *scope, endpoint.id, since, REPORT_TRACE_LIMIT
            )
            report.traces = len(trace_ids)
            groups = span_groups(db, *scope, trace_ids)
            keys = reported_keys(db, *scope, trace_ids, MAX_REPORTED_KEYS)
    except OperationalError as error:
        if not _cancelled(error):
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


class TargetNotPossible(ValueError):
    """The endpoint's settings rule the target out; the message says why and what to do."""


def required_span_kinds(target: Any) -> Optional[frozenset[str]]:
    """The span kinds a target judges one by one; None for a target judged on the whole
    trace (a turn, the conversation, the run)."""
    kind = target.preset.span_kind
    return frozenset({kind}) if kind else None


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
    field = target.preset.mapping_field
    if field is None:
        fix = _traced_fix(capabilities)
        return f"{fix[0].upper()}{fix[1:]}."
    if field in capabilities.mapped:
        return None
    return f"Map {field} in the response mapping, or {_traced_fix(capabilities)}."


def _seen_kinds(report: Optional[EndpointReport], target: Any) -> list[KindReport]:
    kinds = required_span_kinds(target) or frozenset()
    seen = [kind for kind in (report.kinds if report else []) if kind.kind in kinds]
    if target.name:
        named = [k for k in seen if any(n.name == target.name for n in k.names)]
        return named
    return [kind for kind in seen if kind.spans]


def target_availability(
    capabilities: EndpointCapabilities, report: Optional[EndpointReport], target: Any
) -> TargetReport:
    """Whether the endpoint can give ``target`` (an SDK ``Target``) something to judge.

    Only the endpoint's settings make a target ``not_possible``. A whole-trace target is
    ``seen`` whenever it's possible, since every call gives a turn and a run; a per-span one
    is ``seen`` when the report found spans of its kind (and name, when it has one)."""
    on = target.on.value
    hint = _not_possible_hint(capabilities, target)
    if hint is not None:
        return TargetReport(on=on, availability=TargetAvailability.NOT_POSSIBLE, hint=hint)
    if required_span_kinds(target) is None:
        traces = report.traces if report else 0
        return TargetReport(on=on, availability=TargetAvailability.SEEN, traces=traces)
    seen = _seen_kinds(report, target)
    if not seen:
        return TargetReport(
            on=on, availability=TargetAvailability.NOT_SEEN, hint=target.preset.hint
        )
    traces = max(kind.traces for kind in seen)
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
    field = target.preset.mapping_field
    if field is None:
        return _no_spans_reason(capabilities)
    return f"it maps no {field} and {_no_spans_reason(capabilities)}"


def _choices(report: EndpointReport) -> str:
    from rhesis.sdk.metrics.targets import TARGETS, TargetKind

    described = []
    for entry in report.targets:
        if entry.availability is TargetAvailability.NOT_POSSIBLE:
            continue
        target = TARGETS[TargetKind(entry.on)]
        label = target.label
        if target.span_kind and entry.availability is TargetAvailability.SEEN:
            label += f" (seen in {entry.traces} of {report.traces} traces)"
        elif target.span_kind:
            label += " (not seen yet)"
        described.append(label)
    return ", ".join(described)


def not_possible_message(
    endpoint_name: str,
    capabilities: EndpointCapabilities,
    report: EndpointReport,
    target: Any,
    entry: TargetReport,
) -> str:
    hint = entry.hint or ""
    return (
        f"{target.preset.label} can't be judged on {endpoint_name}: "
        f"{_not_possible_reason(capabilities, target)}. "
        f"Targets it can take: {_choices(report)}. "
        f"To judge {_plural(target)}, {hint[:1].lower()}{hint[1:]}"
    )


def not_seen_message(endpoint_name: str, report: EndpointReport, target: Any) -> str:
    what = _plural(target)
    if target.name:
        what = f"{what} named {target.name}"
    days = (datetime.now(timezone.utc) - report.since).days or 1
    return (
        f"No {what} were seen on {endpoint_name} in the last {days} days, so "
        f"{target.preset.label} may find nothing to judge there. {target.preset.hint}"
    )


def check_target_on_endpoint(
    db: Session,
    endpoint: Any,
    target_config: Any,
    load_report: Optional[Callable[[], EndpointReport]] = None,
) -> list[str]:
    """Warnings for a metric judging ``target_config`` on ``endpoint``. Raises
    ``TargetNotPossible`` when the endpoint's settings rule the target out. No check on a
    core install, or for a metric without a target. ``load_report`` lets a caller checking
    several metrics read the report once."""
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
    report = load_report() if load_report else full_endpoint_report(db, endpoint)
    entry = target_availability(capabilities, report, target)
    if entry.availability is TargetAvailability.NOT_POSSIBLE:
        raise TargetNotPossible(
            not_possible_message(endpoint.name, capabilities, report, target, entry)
        )
    if entry.availability is TargetAvailability.NOT_SEEN:
        return [not_seen_message(endpoint.name, report, target)]
    return []


def metric_target_warnings(
    db: Session,
    endpoint_id: Optional[UUID],
    organization_id: str,
    user_id: str,
    target_config: Any,
) -> list[str]:
    """``check_target_on_endpoint`` for a metric saved with an ``endpoint_id``; none without
    one. Raises ``LookupError`` for an endpoint the caller can't see."""
    if endpoint_id is None:
        return []
    endpoint = find_endpoint(db, endpoint_id, organization_id, user_id)
    return check_target_on_endpoint(db, endpoint, target_config)


def find_endpoint(db: Session, endpoint_id: UUID, organization_id: str, user_id: str) -> Any:
    """The endpoint, or ``LookupError`` when the caller can't see it."""
    endpoint = get_endpoint(db, endpoint_id, organization_id, user_id)
    if endpoint is None:
        raise LookupError("Endpoint not found")
    return endpoint
