"""Scoring an output: which metrics run, what they judge, and what is kept."""

from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.batch.evaluation import score
from rhesis.backend.jobs.execution.batch.invocation import TestOutput
from rhesis.backend.jobs.execution.evaluation import conversation_trace
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.sdk.metrics import Expectations, MetricResult
from tests.backend.jobs.execution_doubles import (
    CONVERSATION,
    GOAL_JUDGE,
    TEST_ID,
    make_context,
    make_evaluator,
    metric,
    multi_turn_test,
    single_turn_test,
)

pytestmark = pytest.mark.unit

GOAL = {"Goal Achievement": {"is_successful": True, "score": 0.95}}
TONE = {"Tone": {"is_successful": False, "score": 0.3}}


class TestSingleTurn:
    async def test_metrics_judge_the_answer_against_what_was_expected(self):
        evaluator = make_evaluator(TONE)
        response = {"output": "4", "context": ["math"], "tool_calls": [{"name": "calc"}]}
        configs = [metric()]

        results = await score(
            make_context(metric_configs=configs),
            evaluator,
            single_turn_test(),
            TEST_ID,
            TestOutput(response=response),
            "2+2?",
            "4",
        )

        assert results == TONE
        scored, trace, expectations = evaluator.a_evaluate.call_args.args
        assert scored == configs
        assert isinstance(trace, ResponseTrace)
        assert (trace.input, trace.output, trace.context) == ("2+2?", "4", ["math"])
        assert trace.tool_calls == [{"name": "calc"}]
        assert expectations == Expectations(response="4")

    async def test_a_test_with_no_expected_response_has_none_to_compare_with(self):
        evaluator = make_evaluator()
        await score(
            make_context(metric_configs=[metric()]),
            evaluator,
            single_turn_test(),
            TEST_ID,
            TestOutput(response={"output": "4"}),
        )

        assert evaluator.a_evaluate.call_args.args[2].response is None

    async def test_the_stored_trace_is_not_read_when_no_metric_asks_for_it(self):
        received = {}

        async def a_evaluate(input, output, expectations):
            received.update(input=input, output=output, expectations=expectations)
            return MetricResult(score=1.0)

        sdk_metric = MagicMock(requires_ground_truth=False, a_evaluate=a_evaluate)
        sdk_metric.name = "exact"
        with (
            patch("rhesis.sdk.metrics.MetricFactory.create", return_value=sdk_metric),
            patch(
                "rhesis.backend.app.services.telemetry.evaluation_trace.load_evaluation_trace"
            ) as read_trace,
        ):
            results = await score(
                make_context(metric_configs=[metric("exact", threshold=0.5)]),
                MetricEvaluator(model=MagicMock()),
                single_turn_test(),
                TEST_ID,
                TestOutput(response={"output": "4", "trace_id": "trace-1"}),
                "2+2?",
                "4",
            )

        assert results["exact"]["score"] == 1.0
        assert received == {
            "input": "2+2?",
            "output": "4",
            "expectations": Expectations(response="4"),
        }
        read_trace.assert_not_called()


class TestConversation:
    async def test_other_metrics_judge_what_penelope_judged(self):
        """They see the whole conversation, and expect the same of it as the goal judge."""
        config = {
            "goal": "Book a flight",
            "instructions": "Be polite",
            "restrictions": "No discounts",
        }
        contract = {"prohibited_criteria": ["X"]}
        evaluator = make_evaluator(TONE)
        ctx = make_context(
            per_test_metric_configs={TEST_ID: [metric("My goal", GOAL_JUDGE), metric("Tone")]}
        )
        output = TestOutput(response=dict(CONVERSATION), metrics=GOAL, contract=contract)

        results = await score(ctx, evaluator, multi_turn_test(config), TEST_ID, output)

        # Penelope already judged the goal, so a listed goal metric isn't run again.
        assert results == {**GOAL, **TONE}
        scored, trace, expectations = evaluator.a_evaluate.call_args.args
        assert [config.name for config in scored] == ["Tone"]
        assert trace.is_conversation
        transcript = trace.messages().format_conversation()
        assert "User: Book a flight" in transcript
        assert "Assistant: Booked" in transcript
        assert expectations == Expectations(contract=contract, **config)

    async def test_a_test_with_no_goal_expects_none(self):
        evaluator = make_evaluator()
        await score(
            make_context(metric_configs=[metric()]),
            evaluator,
            multi_turn_test({}),
            TEST_ID,
            TestOutput(response=dict(CONVERSATION)),
        )

        assert evaluator.a_evaluate.call_args.args[2].goal is None

    async def test_a_conversation_with_no_turns_is_not_judged(self):
        evaluator = make_evaluator(TONE)
        results = await score(
            make_context(metric_configs=[metric()]),
            evaluator,
            multi_turn_test(),
            TEST_ID,
            TestOutput(response={"conversation_summary": []}, metrics=GOAL),
        )

        evaluator.a_evaluate.assert_not_called()
        assert results == GOAL

    def test_each_turn_keeps_its_own_context_metadata_and_tool_calls(self):
        first = {
            "penelope_message": "What is policy X?",
            "target_response": "It covers travel",
            "context": ["policy excerpt"],
            "metadata": {"confidence": 0.95},
            "tool_calls": [{"name": "search", "arguments": {"q": "policy"}}],
        }
        second = {"penelope_message": "Tell me more", "target_response": "Details here"}

        messages = conversation_trace({"conversation_summary": [first, second]}).messages()

        assert messages.get_assistant_context() == [["policy excerpt"], None]
        assert messages.get_assistant_metadata() == [{"confidence": 0.95}, None]
        # Read back from the turn's tool spans, which also have an output.
        assert messages.get_assistant_tool_calls() == [
            [{"name": "search", "arguments": {"q": "policy"}, "output": None}],
            None,
        ]


@pytest.mark.parametrize(
    "test, response",
    [(single_turn_test(), {"output": "4"}), (multi_turn_test(), CONVERSATION)],
    ids=["single-turn", "multi-turn"],
)
class TestEitherType:
    async def test_nothing_is_evaluated_without_metrics(self, test, response):
        evaluator = make_evaluator(TONE)
        output = TestOutput(response=dict(response), metrics=GOAL)

        assert await score(make_context(), evaluator, test, TEST_ID, output) == GOAL
        evaluator.a_evaluate.assert_not_called()

    async def test_an_output_that_cannot_be_scored_gets_no_metrics(self, test, response):
        """Not even those that came with it, or one could pass a test that never ran."""
        evaluator = make_evaluator(TONE)
        ctx = make_context(metric_configs=[metric()])
        output = TestOutput(response=dict(response), metrics=GOAL, scoreable=False)

        assert await score(ctx, evaluator, test, TEST_ID, output) == {}
        evaluator.a_evaluate.assert_not_called()

    async def test_a_scoring_failure_is_narrated_and_keeps_the_earlier_metrics(
        self, test, response
    ):
        said = []
        results = await score(
            make_context(metric_configs=[metric()]),
            make_evaluator(error=RuntimeError("judge unavailable")),
            test,
            TEST_ID,
            TestOutput(response=dict(response), metrics=GOAL),
            on_emit=said.append,
        )

        assert results == GOAL
        assert "judge unavailable" in said[0]
