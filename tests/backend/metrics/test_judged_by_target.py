"""A metric with no target is judged by what it reads, not by the test's shape.

A response metric (one reading ``input``/``output``) judges a turn: a one-turn test's only
turn, as always, and a conversation's last one. Anything else reads a conversation whole.
"""

import json
from unittest.mock import MagicMock

from rhesis.backend.metrics.inputs import EvaluationInputs, ResponseTrace
from rhesis.backend.metrics.metric_config import build_metric_evaluate_params
from rhesis.backend.metrics.strategies.connector import _connector_inputs
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import Expectations, MetricConfig, MetricResult

CONVERSATION = [
    {"role": "user", "content": "Book a flight"},
    {"role": "assistant", "content": "Where to?"},
    {"role": "user", "content": "Lisbon, Friday"},
    {"role": "assistant", "content": "Booked: Lisbon, Friday 9:00"},
]


def _response_metric():
    def evaluate(input, output):
        return MetricResult(score=1.0)

    metric = MagicMock(requires_ground_truth=False)
    metric.evaluate = evaluate
    return metric


def _conversation_inputs():
    return EvaluationInputs(
        trace=Trace.from_conversation(CONVERSATION),
        expectations=Expectations(goal="Book a flight to Lisbon"),
    )


class TestNativeMetrics:
    def test_a_one_turn_test_is_judged_as_before(self):
        inputs = EvaluationInputs(trace=ResponseTrace(input="What is 2+2?", output="4"))

        kwargs = build_metric_evaluate_params(_response_metric(), inputs)

        assert (kwargs["input"], kwargs["output"]) == ("What is 2+2?", "4")

    def test_a_response_metric_on_a_conversation_judges_the_last_turn(self):
        kwargs = build_metric_evaluate_params(_response_metric(), _conversation_inputs())

        assert (kwargs["input"], kwargs["output"]) == (
            "Lisbon, Friday",
            "Booked: Lisbon, Friday 9:00",
        )

    def test_anything_but_a_turn_still_reads_the_goal_and_transcript(self):
        judged_input, judged_output = _conversation_inputs().texts(of_turn=False)

        assert judged_input == "Book a flight to Lisbon"
        assert "Book a flight" in judged_output and "Booked: Lisbon" in judged_output


class TestConnectorMetrics:
    """An SDK function served through the connector follows the same rule."""

    @staticmethod
    def _config(accepted, target=None):
        return MetricConfig(
            class_name="sdk_metric",
            backend="sdk",
            name="SDK metric",
            evaluation_examples=json.dumps({"sdk_connection": {"accepted_params": accepted}}),
            target=target,
        )

    def test_a_response_function_on_a_conversation_gets_the_last_turn(self):
        payload = _connector_inputs(self._config(["input", "output"]), _conversation_inputs())

        assert (payload["input"], payload["output"]) == (
            "Lisbon, Friday",
            "Booked: Lisbon, Friday 9:00",
        )

    def test_a_function_reading_the_trace_too_gets_the_last_turn_as_a_native_one(self):
        inputs = _conversation_inputs()

        payload = _connector_inputs(self._config(["input", "output", "trace"]), inputs)

        assert (payload["input"], payload["output"]) == (
            "Lisbon, Friday",
            "Booked: Lisbon, Friday 9:00",
        )
        assert payload["trace"]["root_spans"]

    def test_a_function_reading_only_the_trace_gets_the_conversation(self):
        payload = _connector_inputs(self._config(["trace"]), _conversation_inputs())

        assert payload["input"] == "Book a flight to Lisbon"

    def test_a_one_turn_test_is_sent_as_before(self):
        inputs = EvaluationInputs(trace=ResponseTrace(input="What is 2+2?", output="4"))

        payload = _connector_inputs(self._config(["input", "output"]), inputs)

        assert (payload["input"], payload["output"]) == ("What is 2+2?", "4")
