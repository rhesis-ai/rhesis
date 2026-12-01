"""Turning a generated metric into one to create, against what its endpoint reports."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from rhesis.backend.app.schemas.endpoint_report import EndpointReport, KindReport, NameCount
from rhesis.backend.app.services.endpoint_report import TargetNotPossible, with_targets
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
