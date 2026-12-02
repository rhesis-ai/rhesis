"""Turning a generated metric into one to create, against what its endpoint reports."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from rhesis.backend.app.schemas.endpoint_report import EndpointReport, KindReport, NameCount
from rhesis.backend.app.services.endpoint_report import (
    TargetNotPossible,
    steps_named,
    with_targets,
)
from rhesis.backend.app.services.endpoint_report import endpoint_capabilities as capabilities_of
from rhesis.backend.app.services.metric_generation import build_generated_metric

_GENERATED = {
    "name": "Refund Policy",
    "description": "Checks that each refund follows the policy.",
    "evaluation_prompt": "The refund amount is within the policy limit.",
    "evaluation_steps": "Step 1:\nRead the refund.\n---\nStep 2:\nScore it.",
    "reasoning": "Quote the amount.",
    "explanation": "A fail means a refund broke the policy.",
    "score_type": "numeric",
    "min_score": 0.0,
    "max_score": 1.0,
    "threshold": 0.5,
    "threshold_operator": ">=",
}
_REFUND_CALL = {"on": "tool_call", "name": "issue_refund"}


def _endpoint(response_mapping):
    return SimpleNamespace(
        name="Support REST",
        connection_type="REST",
        disable_tracing=False,
        endpoint_metadata={"propagate_trace_context": False},
        response_mapping=response_mapping,
        request_mapping=None,
    )


def _report(endpoint, *kinds):
    report = EndpointReport(
        endpoint_id=uuid.uuid4(),
        since=datetime.now(timezone.utc) - timedelta(days=7),
        traces=20,
        kinds=[
            KindReport(
                kind="tool.invoke",
                target="tool_call",
                spans=12,
                traces=12,
                reported_share=1.0,
                timed_share=0.0,
                names=[NameCount(name="issue_refund", count=12)],
            )
            for _ in kinds
        ],
    )
    return with_targets(report, capabilities_of(endpoint))


@pytest.mark.unit
class TestTargetFromTheReport:
    def test_a_reported_tool_call_is_kept(self):
        endpoint = _endpoint({"output": "$.reply", "tool_calls": "$.tools"})
        report = _report(endpoint, "tool_call")

        metric, warnings = build_generated_metric(
            {**_GENERATED, "target": _REFUND_CALL}, endpoint, report
        )

        assert metric.config["target"] == _REFUND_CALL
        assert warnings == []

    def test_a_tool_call_the_endpoint_cant_report_creates_nothing(self):
        """Not a judge of the turn instead: the caller is told what to map."""
        endpoint = _endpoint({"output": "$.reply"})

        with pytest.raises(TargetNotPossible) as raised:
            build_generated_metric(
                {**_GENERATED, "target": _REFUND_CALL}, endpoint, _report(endpoint)
            )

        assert "map tool_calls in the response mapping" in str(raised.value)

    def test_a_tool_call_not_seen_yet_is_kept_with_a_warning(self):
        endpoint = _endpoint({"output": "$.reply", "tool_calls": "$.tools"})

        metric, [warning] = build_generated_metric(
            {**_GENERATED, "target": _REFUND_CALL}, endpoint, _report(endpoint)
        )

        assert metric.config["target"] == _REFUND_CALL
        assert warning.startswith("No tool calls named issue_refund were seen on Support REST")

    def test_no_proposed_target_says_the_default_is_used(self):
        metric, [warning] = build_generated_metric(dict(_GENERATED))

        assert metric.config["target"] == {"on": "turn"}
        assert warning.startswith("The generator proposed no target.")


@pytest.mark.unit
class TestCriteriaThatReadAStep:
    _CRITERIA = {
        **_GENERATED,
        "evaluation_prompt": "Each issue_refund tool call's arguments follow the refund policy.",
    }

    # The conversation is refused on this endpoint anyway: it isn't multi-turn.
    @pytest.mark.parametrize("fallback", ["turn", "run"])
    def test_a_coarser_target_on_an_output_only_endpoint_creates_nothing(self, fallback):
        """F02: a judge of the turn whose criteria read tool calls, on an endpoint that can't
        report them, would judge the reply instead."""
        endpoint = _endpoint({"output": "$.reply"})

        with pytest.raises(TargetNotPossible) as raised:
            build_generated_metric(
                {**self._CRITERIA, "target": {"on": fallback}}, endpoint, _report(endpoint)
            )

        message = str(raised.value)
        assert message.startswith("The criteria read tool calls, and Support REST can't")
        assert "map tool_calls in the response mapping" in message

    def test_the_same_criteria_are_fine_where_tool_calls_are_mapped(self):
        endpoint = _endpoint({"output": "$.reply", "tool_calls": "$.tools"})

        metric, _ = build_generated_metric(
            {**self._CRITERIA, "target": {"on": "turn"}}, endpoint, _report(endpoint, "tool_call")
        )

        assert metric.config["target"] == {"on": "turn"}

    def test_a_step_target_the_metric_cant_take_doesnt_fall_back_to_the_turn(self):
        """The fallback to the default target is the stand-in this refuses."""
        endpoint = _endpoint({"output": "$.reply"})
        generated = {**self._CRITERIA, "target": {"on": "tool_call", "where": "nonsense"}}

        with pytest.raises(TargetNotPossible):
            build_generated_metric(generated, endpoint, _report(endpoint))

    def test_an_unreadable_target_falls_back_with_a_warning(self):
        endpoint = _endpoint({"output": "$.reply"})

        metric, warnings = build_generated_metric(
            {**_GENERATED, "target": {"on": "bogus"}}, endpoint, _report(endpoint)
        )

        assert metric.config["target"] == {"on": "turn"}
        assert "doesn't fit this metric" in warnings[-1]

    def test_criteria_about_the_reply_alone_keep_the_turn(self):
        endpoint = _endpoint({"output": "$.reply"})

        metric, _ = build_generated_metric(
            {**_GENERATED, "target": {"on": "turn"}}, endpoint, _report(endpoint)
        )

        assert metric.config["target"] == {"on": "turn"}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("Check the tool call arguments.", ["tool_call"]),
        ("Each tool_call must succeed.", ["tool_call"]),
        ("The tool's result is quoted.", ["tool_call"]),
        ("The retrieved documents are relevant.", ["retrieval"]),
        ("The reply is polite and mentions the refund.", []),
        ("Uses the right tools for the job.", []),
    ],
)
def test_steps_named(text, named):
    assert [step.value for step in steps_named(text)] == named
