"""A turn the endpoint failed on never passes a metric, nor does a conversation ending on one."""

import pytest

from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import MetricResult
from rhesis.sdk.metrics.targets import evaluate_target


class _AlwaysPasses:
    """A judge that likes everything, even an error page."""

    threshold = 0.5

    def evaluate(self, input="", output="", trace=None):
        return MetricResult(score=1.0, details={"is_successful": True, "reason": "Great"})


def _trace(*statuses):
    roots = [
        {
            "span_id": str(n) * 16,
            "span_name": "endpoint.invoke",
            "status_code": status,
            "status_message": "HTTP 503" if status == "ERROR" else None,
            "attributes": {"rhesis.conversation.input": "Hi", "rhesis.conversation.output": "ok"},
        }
        for n, status in enumerate(statuses)
    ]
    return Trace.model_validate({"trace_id": "t" * 32, "root_spans": roots})


class TestAFailedReplyNeverPasses:
    def test_a_turn(self):
        result = evaluate_target(_AlwaysPasses(), _trace("OK", "ERROR"), "turn")
        assert result.details["is_successful"] is False
        assert "HTTP 503" in result.details["reason"]

    def test_a_single_turn(self):
        result = evaluate_target(_AlwaysPasses(), _trace("ERROR"), "turn")
        assert result.details["is_successful"] is False

    @pytest.mark.parametrize("target", ["conversation", "run"])
    def test_a_conversation_ending_on_one(self, target):
        result = evaluate_target(_AlwaysPasses(), _trace("OK", "ERROR"), target)
        assert result.details["is_successful"] is False
        assert "failed on the last turn" in result.details["reason"]

    def test_one_the_agent_recovered_from_is_the_metrics_to_judge(self):
        result = evaluate_target(_AlwaysPasses(), _trace("ERROR", "OK"), "conversation")
        assert result.details["is_successful"] is True
