"""What an endpoint can report, from its settings alone."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from rhesis.backend.app.constants import MappedField, TargetAvailability
from rhesis.backend.app.schemas.endpoint_report import (
    EndpointCapabilities,
    EndpointReport,
    KindReport,
    NameCount,
)
from rhesis.backend.app.services.endpoint_report import (
    TargetNotPossible,
    check_target_on_endpoint,
    contradicts,
    endpoint_capabilities,
    gets_traced_spans,
    mapping_fields,
    required_span_kinds,
    required_span_names,
    target_availability,
    unreported_targets,
    with_targets,
)
from rhesis.sdk.metrics.targets import Target


@pytest.mark.unit
@pytest.mark.parametrize("name", ["MappedField", "TargetAvailability", "EndpointTraceTier"])
def test_enums_match_the_sdk(name):
    """The SDK's copies parse what the backend sends, so the two lists stay the same."""
    from rhesis.backend.app import constants
    from rhesis.sdk.entities import endpoint_report

    backend = {member.name: member.value for member in getattr(constants, name)}
    sdk = {member.name: member.value for member in getattr(endpoint_report, name)}
    assert backend == sdk


@pytest.mark.unit
def test_one_recorded_span_among_thousands_is_traced():
    """The shown share rounds to 0, but the tier counts the span."""
    from rhesis.backend.app.constants import EndpointTraceTier
    from rhesis.backend.app.crud.endpoint_report import SpanGroup
    from rhesis.backend.app.services.endpoint_report import _fill

    group = SpanGroup(
        kind="tool.invoke",
        name="lookup_order",
        spans=5000,
        reported=4999,
        timed=1,
        with_status=0,
        with_tokens=0,
        with_cost=0,
        trace_ids=["t1"],
        recorded_trace_ids=["t1"],
    )
    report = EndpointReport(endpoint_id=uuid.uuid4(), since=datetime.now(timezone.utc))
    report.traces = 1

    filled = _fill(report, [group], [])

    assert filled.kinds[0].timed_share == 0.0
    assert filled.tier == EndpointTraceTier.TRACED


def _endpoint(**fields):
    defaults = {
        "connection_type": "REST",
        "disable_tracing": False,
        "endpoint_metadata": None,
        "response_mapping": None,
        "request_mapping": None,
    }
    return SimpleNamespace(**{**defaults, **fields})


@pytest.mark.unit
class TestEndpointCapabilities:
    def test_rest_with_mappings(self):
        caps = endpoint_capabilities(
            _endpoint(
                response_mapping={
                    "output": "$.answer",
                    "tool_calls": "$.tools",
                    "metadata": "$.meta",
                    "session_id": "$.session",
                    "context": "  ",
                }
            )
        )
        assert caps.mapped == [
            MappedField.OUTPUT,
            MappedField.TOOL_CALLS,
            MappedField.METADATA,
            MappedField.CONVERSATION_ID,
        ]
        assert caps.multi_turn is True
        assert caps.tracing is True
        assert caps.trace_context is True
        assert gets_traced_spans(caps) is True

    def test_rest_without_mappings(self):
        caps = endpoint_capabilities(_endpoint())
        assert caps.mapped == []
        assert caps.multi_turn is False
        assert caps.connection_type == "REST"

    def test_history_in_the_request_holds_a_conversation(self):
        caps = endpoint_capabilities(_endpoint(request_mapping={"messages": "{{ messages }}"}))
        assert caps.multi_turn is True
        assert caps.takes_history is True

    def test_no_messages_in_the_request_takes_no_history(self):
        caps = endpoint_capabilities(_endpoint(request_mapping={"query": "{{ input }}"}))
        assert caps.takes_history is False

    def test_sdk_gets_traced_spans_without_trace_context(self):
        caps = endpoint_capabilities(
            _endpoint(connection_type="SDK", endpoint_metadata={"propagate_trace_context": False})
        )
        assert caps.trace_context is False
        assert gets_traced_spans(caps) is True

    def test_websocket_with_trace_context_off_gets_no_traced_spans(self):
        caps = endpoint_capabilities(
            _endpoint(
                connection_type="WebSocket", endpoint_metadata={"propagate_trace_context": False}
            )
        )
        assert caps.trace_context is False
        assert gets_traced_spans(caps) is False

    def test_rest_with_trace_context_off_gets_no_traced_spans(self):
        endpoint = _endpoint(endpoint_metadata={"propagate_trace_context": False})
        caps = endpoint_capabilities(endpoint)
        assert gets_traced_spans(caps) is False

    def test_tracing_off(self):
        caps = endpoint_capabilities(_endpoint(connection_type="SDK", disable_tracing=True))
        assert caps.tracing is False
        assert gets_traced_spans(caps) is False

    def test_reads_a_response_schema_too(self):
        from rhesis.backend.app.schemas.endpoint import EndpointMetadata

        endpoint = _endpoint(endpoint_metadata=EndpointMetadata(propagate_trace_context=False))
        assert endpoint_capabilities(endpoint).trace_context is False


def _caps(*mapped, connection_type="REST", tracing=True, trace_context=True, multi_turn=False):
    return EndpointCapabilities(
        tracing=tracing,
        trace_context=trace_context,
        connection_type=connection_type,
        mapped=list(mapped),
        multi_turn=multi_turn,
        takes_history=False,
    )


def _report(*kinds, traces=42):
    return EndpointReport(
        endpoint_id=uuid.uuid4(),
        since=datetime.now(timezone.utc) - timedelta(days=7),
        traces=traces,
        kinds=[
            KindReport(
                kind=kind,
                spans=40,
                traces=30,
                reported_share=0.0,
                timed_share=1.0,
                names=[NameCount(name="issue_refund", count=12)],
            )
            for kind in kinds
        ],
    )


def _availability(caps, on, report=None, **narrowing):
    return target_availability(caps, report, Target(on=on, **narrowing))


# Neither traced spans nor a mapping: REST with trace context off.
_BARE = {"trace_context": False}


@pytest.mark.unit
class TestTargetAvailability:
    @pytest.mark.parametrize("on", ["turn", "run"])
    def test_whole_trace_targets_are_never_ruled_out(self, on):
        none_yet = _availability(_caps(tracing=False), on, _report(traces=0))
        assert none_yet.availability == TargetAvailability.NOT_SEEN
        assert none_yet.hint is None
        seen = _availability(_caps(tracing=False), on, _report())
        assert seen.availability == TargetAvailability.SEEN
        assert seen.traces == 42

    def test_conversation_needs_an_endpoint_that_holds_one(self):
        entry = _availability(_caps(), "conversation")
        assert entry.availability == TargetAvailability.NOT_POSSIBLE
        assert "conversation id" in entry.hint
        held = _availability(_caps(multi_turn=True), "conversation", _report())
        assert held.availability == TargetAvailability.SEEN

    @pytest.mark.parametrize(
        ("on", "field"),
        [("tool_call", "tool_calls"), ("retrieval", "context")],
    )
    def test_mapped_kinds_need_their_field_or_traced_spans(self, on, field):
        ruled_out = _availability(_caps(**_BARE), on)
        assert ruled_out.availability == TargetAvailability.NOT_POSSIBLE
        assert ruled_out.hint == (
            f"Map {field} in the response mapping, or turn on trace context, so the "
            "endpoint's own spans join its traces."
        )
        mapped = _availability(_caps(field, **_BARE), on)
        assert mapped.availability == TargetAvailability.NOT_SEEN
        assert _availability(_caps(), on).availability == TargetAvailability.NOT_SEEN
        tracing_off = _availability(_caps(tracing=False), on)
        assert tracing_off.hint == f"Map {field} in the response mapping, or turn on tracing."

    @pytest.mark.parametrize("on", ["model_call", "agent", "guardrail"])
    def test_traced_only_kinds_need_traced_spans(self, on):
        mapped = ("tool_calls", "context", "usage")
        ruled_out = _availability(_caps(*mapped, **_BARE), on)
        assert ruled_out.availability == TargetAvailability.NOT_POSSIBLE
        assert ruled_out.hint.startswith("Turn on trace context")
        sdk = _caps(connection_type="SDK", trace_context=False)
        assert _availability(sdk, on).availability == TargetAvailability.NOT_SEEN

    def test_seen_when_the_report_has_the_kind(self):
        entry = _availability(_caps(), "tool_call", _report("tool.invoke"))
        assert entry.availability == TargetAvailability.SEEN
        assert entry.traces == 30
        assert entry.hint is None

    def test_a_name_must_have_been_seen_too(self):
        report = _report("tool.invoke")
        named = _availability(_caps(), "tool_call", report, name="issue_refund")
        assert named.availability == TargetAvailability.SEEN
        other = _availability(_caps(), "tool_call", report, name="cancel_order")
        assert other.availability == TargetAvailability.NOT_SEEN


def _span_target(*where):
    return Target.spans(where=list(where))


@pytest.mark.unit
class TestSpanTargetAvailability:
    """A span target is read through its span form, as the presets are."""

    def test_kinds_and_names_come_from_its_conditions(self):
        target = Target.spans(kind="tool_call", name=["issue_refund", "cancel_order"])
        assert required_span_kinds(target) == {"tool.invoke"}
        assert required_span_names(target) == {"issue_refund", "cancel_order"}
        preset = Target(on="tool_call", name="issue_refund")
        assert required_span_kinds(preset) == {"tool.invoke"}
        assert required_span_names(preset) == {"issue_refund"}

    def test_whole_trace_targets_have_no_kinds(self):
        assert required_span_kinds(Target(on="run")) is None
        assert required_span_kinds(Target(on="turn")) is None

    def test_a_span_target_without_a_kind_takes_any(self):
        target = _span_target(("app.tier", "==", "gold"))
        assert required_span_kinds(target) == frozenset()
        assert required_span_names(target) is None

    def test_a_tool_call_span_target_needs_tool_calls_or_traced_spans(self):
        target = Target.spans(kind="tool_call", where=[("status", "==", "ok")])
        ruled_out = target_availability(_caps(**_BARE), None, target)
        assert ruled_out.availability == TargetAvailability.NOT_POSSIBLE
        assert ruled_out.hint.startswith("Map tool_calls in the response mapping")
        mapped = target_availability(_caps("tool_calls", **_BARE), None, target)
        assert mapped.availability == TargetAvailability.NOT_SEEN

    def test_a_model_call_span_target_needs_traced_spans(self):
        target = Target.spans(kind="model_call")
        ruled_out = target_availability(_caps("usage", **_BARE), None, target)
        assert ruled_out.availability == TargetAvailability.NOT_POSSIBLE
        assert ruled_out.hint.startswith("Turn on trace context")

    def test_seen_by_kind_and_name_in_the_report(self):
        report = _report("tool.invoke")
        named = Target.spans(kind="tool_call", name="issue_refund")
        assert target_availability(_caps(), report, named).traces == 30
        other = Target.spans(kind="tool_call", name="cancel_order")
        unseen = target_availability(_caps(), report, other)
        assert unseen.availability == TargetAvailability.NOT_SEEN
        assert unseen.hint == Target(on="tool_call").hint

    def test_contradicting_kinds_match_nothing_rather_than_any_kind(self):
        target = _span_target(("kind", "==", "tool.invoke"), ("kind", "==", "retrieval"))
        assert contradicts(target)
        assert mapping_fields(target) == frozenset()
        entry = target_availability(_caps(), _report("tool.invoke"), target)
        assert entry.availability == TargetAvailability.NOT_POSSIBLE
        assert not contradicts(_span_target(("kind", "in", ["tool.invoke", "retrieval"])))

    def test_a_turn_with_conditions_reads_a_counted_value(self):
        target = Target(on="turn", where=[{"field": "app.channel", "op": "==", "value": "x"}])
        entry = target_availability(_caps(), _report(), target, seen_traces=0)
        assert (entry.availability, entry.hint) == (TargetAvailability.NOT_SEEN, None)

    def test_a_counted_value_wins_over_the_report(self):
        target = Target.spans(kind="tool_call")
        counted = target_availability(_caps(), _report("tool.invoke"), target, seen_traces=0)
        assert counted.availability == TargetAvailability.NOT_SEEN
        seen = target_availability(_caps(), None, target, seen_traces=3)
        assert (seen.availability, seen.traces) == (TargetAvailability.SEEN, 3)


@pytest.mark.unit
class TestCheckTargetOnEndpoint:
    def test_refuses_a_target_the_settings_rule_out(self):
        endpoint = _endpoint(
            name="Support API",
            response_mapping={"tool_calls": "$.tools"},
            endpoint_metadata={"propagate_trace_context": False},
        )
        report = with_targets(_report("tool.invoke"), endpoint_capabilities(endpoint))

        with pytest.raises(TargetNotPossible) as refused:
            check_target_on_endpoint(endpoint, {"on": "retrieval"}, lambda: report)

        assert str(refused.value) == (
            "Each retrieval can't be judged on Support API: it maps no context and it sends "
            "no trace context, so its own spans can't join its traces. Targets it can take: "
            "Each turn, The whole run, Each tool call (seen in 30 of 42 traces). To judge "
            "retrievals, map context in the response mapping, or turn on trace context, so "
            "the endpoint's own spans join its traces."
        )

    def test_warns_on_a_target_not_seen(self):
        endpoint = _endpoint(name="Support API")
        report = with_targets(_report(), endpoint_capabilities(endpoint))

        warnings = check_target_on_endpoint(endpoint, {"on": "agent"}, lambda: report)

        assert len(warnings) == 1
        assert warnings[0].startswith("No agent runs were seen on Support API in the last 7")

    def test_lists_only_targets_the_metric_can_take(self):
        endpoint = _endpoint(
            name="Support API",
            response_mapping={"tool_calls": "$.tools"},
            endpoint_metadata={"propagate_trace_context": False},
        )
        report = with_targets(_report("tool.invoke"), endpoint_capabilities(endpoint))

        with pytest.raises(TargetNotPossible) as refused:
            check_target_on_endpoint(
                endpoint,
                {"on": "retrieval"},
                lambda: report,
                supported=["conversation", "run", "retrieval"],
            )

        assert "Targets it can take: The whole run. To judge" in str(refused.value)

    def test_a_report_cut_short_says_so_instead_of_not_seen(self):
        endpoint = _endpoint(name="Support API")
        report = with_targets(_report(), endpoint_capabilities(endpoint))
        report.partial = True

        warnings = check_target_on_endpoint(endpoint, {"on": "agent"}, lambda: report)

        assert warnings == [
            "Reading the recent traces of Support API took too long, so whether it reports "
            "agent runs isn't known yet."
        ]

    def test_turn_and_run_never_warn_without_traces(self):
        endpoint = _endpoint(name="Support API")
        report = with_targets(_report(traces=0), endpoint_capabilities(endpoint))
        for on in ("turn", "run"):
            assert check_target_on_endpoint(endpoint, {"on": on}, lambda: report) == []

    def test_whole_trace_targets_need_no_report(self):
        def no_report():
            raise AssertionError("read the report")

        endpoint = _endpoint(name="Support API")
        assert check_target_on_endpoint(endpoint, {"on": "turn"}, no_report) == []
        assert check_target_on_endpoint(endpoint, None, no_report) == []


@pytest.mark.unit
class TestUnreportedTargets:
    def test_output_only_rest_without_trace_context_cant_report_tool_calls(self):
        endpoint = _endpoint(endpoint_metadata={"propagate_trace_context": False})

        unreported = unreported_targets(endpoint)

        assert "tool_call" in unreported and "map tool_calls" in unreported["tool_call"].lower()

    def test_mapped_tool_calls_are_reported(self):
        endpoint = _endpoint(
            response_mapping={"tool_calls": "$.tools"},
            endpoint_metadata={"propagate_trace_context": False},
        )

        assert "tool_call" not in unreported_targets(endpoint)

    def test_a_traced_endpoint_reports_every_kind(self):
        assert unreported_targets(_endpoint(connection_type="SDK")) == {}
