"""A metric with no stored target is judged on its default target.

A response metric (one reading ``input``/``output``) judges each reply: a one-message test's
only one, as always, and every one of a conversation, combined into one verdict. A
conversational metric judges the conversation once. An SDK metric follows the same rule by
the parameters its function declares.
"""

import asyncio
import json

import pytest

from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import EvaluationInputs, ResponseTrace
from rhesis.backend.metrics.metric_config import evaluate_metric, validate_metric_configs
from rhesis.backend.metrics.strategies.connector import ConnectorStrategy
from rhesis.sdk.entities.trace import GIVEN_TURN, TURN_SOURCE_ATTRIBUTE, Trace
from rhesis.sdk.metrics import Expectations, MetricConfig, MetricResult
from rhesis.sdk.metrics.base import BaseMetric
from rhesis.sdk.metrics.conversational.base import ConversationalMetricBase

#: Replies of ten characters or fewer pass; the second is too long.
CONVERSATION = [
    {"role": "user", "content": "Book a flight"},
    {"role": "assistant", "content": "Where to?"},
    {"role": "user", "content": "Lisbon, Friday"},
    {"role": "assistant", "content": "Booked: Lisbon, Friday 9:00"},
    {"role": "user", "content": "Thanks"},
    {"role": "assistant", "content": "Enjoy!"},
]


class ShortReply(BaseMetric):
    """Passes when the output is at most ten characters."""

    def __init__(self):
        super().__init__(MetricConfig(name="Short reply"), model=None)

    def set_model(self, model):
        return model

    def evaluate(self, input=None, output=None):
        passed = len(output) <= 10
        return MetricResult(
            score=float(len(output)),
            details={"reason": f"{len(output)} chars", "is_successful": passed},
        )


class WholeConversation(ConversationalMetricBase):
    def __init__(self):
        super().__init__(MetricConfig(name="Whole conversation"))
        self.judged = []

    def _set_model(self, model):
        return None

    def evaluate(self, trace=None, expectations=None):
        self.judged.append(trace)
        return MetricResult(score=1.0, details={"reason": "Kept the goal", "is_successful": True})


def _default(config: MetricConfig):
    [validated], invalid = validate_metric_configs([config])
    assert not invalid
    return validated.target


def _native(class_name, target=None):
    return MetricConfig(
        class_name=class_name,
        backend="rhesis",
        name=class_name,
        evaluation_prompt="Judge it",
        score_type="numeric",
        threshold=0.5,
        target=target,
    )


def _sdk(accepted=("input", "output"), target=None):
    connection = {"sdk_connection": {"metric_name": "short_reply"}}
    if accepted is not None:
        connection["sdk_connection"]["accepted_params"] = list(accepted)
    return MetricConfig(
        class_name="short_reply",
        backend="sdk",
        name="short_reply",
        threshold=10,
        threshold_operator="<=",
        evaluation_examples=json.dumps(connection),
        target=target,
    )


def _one_message():
    return EvaluationInputs(trace=ResponseTrace(input="What is 2+2?", output="4"))


def _conversation(first_is_history=False):
    trace = Trace.from_conversation(CONVERSATION)
    if first_is_history:
        trace.root_spans[0].attributes[TURN_SOURCE_ATTRIBUTE] = GIVEN_TURN
    return EvaluationInputs(trace=trace, expectations=Expectations(goal="Book a flight"))


@pytest.mark.unit
class TestTheDefault:
    """The rule the metric's page shows (``metric_targets``), filled in before judging."""

    def test_a_response_metric_judges_each_turn(self):
        assert _default(_native("NumericJudge")) == {"on": "turn"}

    def test_a_conversational_metric_judges_the_whole_test(self):
        assert _default(_native("GoalAchievementJudge")) == {"on": "conversation"}

    def test_a_metric_reading_only_the_trace_judges_the_run(self):
        assert _default(_native("ToolCallTrajectory")) == {"on": "run"}

    def test_a_stored_target_is_kept(self):
        assert _default(_native("NumericJudge", {"on": "tool_call"})) == {"on": "tool_call"}

    def test_an_sdk_metric_by_the_parameters_its_function_reads(self):
        assert _default(_sdk(("input", "output"))) == {"on": "turn"}
        assert _default(_sdk(("trace",))) == {"on": "run"}

    def test_an_sdk_metric_from_an_older_sdk_judges_each_turn(self):
        """Its parameters weren't recorded: it takes a judge's default, as its page says."""
        assert _default(_sdk(accepted=None)) == {"on": "turn"}

    def test_the_callers_config_is_left_as_it_was(self):
        config = _native("NumericJudge")

        validate_metric_configs([config])

        assert config.target is None


@pytest.mark.unit
class TestNativeMetrics:
    def test_a_one_message_test_is_judged_as_1_of_1(self):
        metric = ShortReply()

        result = evaluate_metric(metric, _one_message(), _default(_native("NumericJudge")))

        own = metric.evaluate(input="What is 2+2?", output="4")
        assert result.score == own.score
        assert result.details["reason"] == "1 of 1 turn passed."
        assert result.details["is_successful"] is True
        assert (result.details["matched"], result.details["passed"]) == (1, 1)
        assert result.details["target"] == "turn"

    def test_each_turn_of_a_conversation_is_judged_and_combined(self):
        result = evaluate_metric(ShortReply(), _conversation(), {"on": "turn"})

        details = result.details
        assert details["target"] == "turn" and details["label"] == "turns"
        assert (details["matched"], details["passed"]) == (3, 2)
        assert details["is_successful"] is False
        assert details["reason"] == "2 of 3 turns passed. #2: 27 chars"
        assert [row["turn"] for row in details["spans"]] == [0, 1, 2]
        assert [row["is_successful"] for row in details["spans"]] == [True, False, True]

    def test_history_is_left_out(self):
        result = evaluate_metric(ShortReply(), _conversation(first_is_history=True), "turn")

        assert [row["turn"] for row in result.details["spans"]] == [1, 2]

    def test_a_conversational_metric_is_judged_once_on_the_whole_conversation(self):
        metric = WholeConversation()
        inputs = _conversation()

        result = evaluate_metric(metric, inputs, _default(_native("GoalAchievementJudge")))

        [judged] = metric.judged
        assert judged is inputs.trace and len(judged.root_spans) == 3
        assert result.details == {
            "reason": "Kept the goal",
            "is_successful": True,
            "target": "conversation",
        }


class _Sender:
    def __init__(self):
        self.sent = []

    async def __call__(self, metric_run_id, metric_name, inputs):
        self.sent.append(inputs)
        return {"status": "success", "score": float(len(inputs["output"])), "details": {}}


def _connector(config, inputs):
    sender = _Sender()
    [validated], _ = validate_metric_configs([config])
    results = asyncio.run(
        ConnectorStrategy(connector_metric_sender=sender).a_evaluate([validated], inputs)
    )
    return sender.sent, results[config.name]


@pytest.mark.unit
class TestConnectorMetrics:
    """An SDK function served through the connector follows the same rule."""

    def test_a_one_message_test_is_sent_as_its_one_reply(self):
        sent, result = _connector(_sdk(), _one_message())

        assert [(s["input"], s["output"]) for s in sent] == [("What is 2+2?", "4")]
        assert result["is_successful"] is True
        assert (result["matched"], result["passed"]) == (1, 1)

    def test_each_turn_of_a_conversation_is_sent_on_its_own(self):
        sent, result = _connector(_sdk(), _conversation())

        assert [s["output"] for s in sent] == ["Where to?", "Booked: Lisbon, Friday 9:00", "Enjoy!"]
        assert (result["matched"], result["passed"], result["is_successful"]) == (3, 2, False)

    def test_one_from_an_older_sdk_does_the_same(self):
        sent, _ = _connector(_sdk(accepted=None), _conversation())

        assert len(sent) == 3

    def test_a_function_reading_only_the_trace_gets_the_conversation_once(self):
        sent, _ = _connector(_sdk(("trace",)), _conversation())

        [payload] = sent
        assert payload["input"] == "Book a flight"
        assert payload["trace"]["root_spans"]


@pytest.mark.unit
def test_the_evaluator_judges_a_rule_without_a_target_on_each_turn():
    """End to end through the evaluator, with a native rule that needs no model."""
    rule = MetricConfig(
        class_name="FieldRule",
        backend="rhesis",
        name="Short reply",
        parameters={"field": "length.output", "op": "<=", "value": 10},
    )

    results = MetricEvaluator().evaluate([rule], Trace.from_conversation(CONVERSATION))

    judged = results["Short reply"]
    assert (judged["matched"], judged["passed"], judged["label"]) == (3, 2, "turns")
    assert judged["is_successful"] is False
