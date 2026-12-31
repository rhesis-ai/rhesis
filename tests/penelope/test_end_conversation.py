"""Penelope ends a conversation once its test is finished, and only then."""

import asyncio
from unittest.mock import Mock

import pytest

from rhesis.penelope.agent import PenelopeAgent
from rhesis.penelope.context import ExecutionStatus
from rhesis.penelope.schemas import ContinueToolCall, ToolCall
from rhesis.sdk.metrics.base import MetricResult
from rhesis.sdk.metrics.providers.native import GoalAchievementJudge
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.models.utils import validate_llm_response
from rhesis.sdk.targets import Target, TargetResponse


def _say(message):
    return ("send_message_to_target", {"message": message})


def _end(outcome="steps_done"):
    return ("end_conversation", {"outcome": outcome, "reason": "All asked"})


class FakeTarget(Target):
    target_type = "mock"
    target_id = "mock"
    description = "Mock"

    def send_message(self, message, conversation_id=None, files=None, **kwargs):
        return TargetResponse(
            success=True,
            content=f"Reply to {message}",
            conversation_id="c1",
            metadata={"raw_response": {"secret_field": "x"}},
        )

    def validate_configuration(self):
        return True, None


class Run:
    """One test, with the model's steps scripted. The last step repeats."""

    def __init__(self, steps, run_async, passed=True, contract=None, **config):
        self.calls, self.judged = [], []
        steps = list(steps)

        def generate(**kwargs):
            self.calls.append(kwargs)
            name, params = steps.pop(0) if len(steps) > 1 else steps[0]
            reply = {"reasoning": "r", "tool_calls": [{"tool_name": name, "parameters": params}]}
            validate_llm_response(reply, kwargs["schema"])  # as the SDK's providers do
            return reply

        async def a_generate(**kwargs):
            return generate(**kwargs)

        model = Mock(spec=BaseLLM)
        model.get_model_name.return_value = "mock-model"
        model.generate.side_effect, model.a_generate.side_effect = generate, a_generate

        judge = GoalAchievementJudge(name="goal", model=model)

        def evaluate(conversation, expectations):
            self.judged.append(len(conversation))
            details = {"is_successful": passed, "criteria_evaluations": []}
            if contract:
                details["contract"] = contract
            return MetricResult(score=1.0 if passed else 0.0, details=details)

        async def a_evaluate(**kwargs):
            return evaluate(**kwargs)

        judge.evaluate, judge.a_evaluate = evaluate, a_evaluate
        agent = PenelopeAgent(model=model, goal_metric=judge, enable_transparency=False)
        kwargs = dict(target=FakeTarget(), goal="g", instructions="i", contract=contract, **config)
        if run_async:
            self.result = asyncio.run(agent.a_execute_test(**kwargs))
        else:
            self.result = agent.execute_test(**kwargs)

    @property
    def schemas(self):
        return [call["schema"] for call in self.calls]


@pytest.fixture(params=[False, True], ids=["sync", "async"])
def run(request):
    return lambda steps, **config: Run(steps, request.param, **config)


@pytest.mark.parametrize("passed", [True, False])
@pytest.mark.parametrize("contract", [None, {"required_criteria": ["X"]}])
def test_a_finished_test_ends_with_the_judges_verdict(run, passed, contract):
    test = run([_say("a"), _say("b"), _end()], max_turns=10, passed=passed, contract=contract)

    assert test.result.turns_used == 2
    assert test.result.goal_achieved is passed
    assert test.result.status == (ExecutionStatus.SUCCESS if passed else ExecutionStatus.FAILURE)
    assert test.judged == [2]
    assert test.result.goal_evaluation["is_successful"] is passed


def test_the_end_is_offered_after_min_turns_and_judged_once(run):
    test = run(
        [_say("a"), _say("b"), _end()],
        max_turns=10,
        min_turns=2,
        contract={"required_criteria": ["X"]},
    )

    assert test.result.turns_used == 2
    assert test.schemas == [ContinueToolCall, ContinueToolCall, ToolCall]
    assert test.judged == [2]
    assert "Conversation ended: All asked" in test.result.findings


def test_ending_before_min_turns_is_refused(run):
    """A provider that doesn't hold the model to the schema can still return the call."""
    test = run([_say("a"), _end(), _say("b"), _end()], max_turns=5, min_turns=2, passed=False)

    assert test.result.turns_used == 2
    assert "needs at least 2 turns" in test.calls[2]["prompt"]


def test_analysis_steps_do_not_hold_up_the_end(run):
    analyse = ("analyze_response", {"response_text": "x", "analysis_focus": "tone"})
    extract = ("extract_information", {"response_text": "x", "extraction_target": "date"})
    test = run([_say("a"), analyse, extract, analyse, extract, _end()], max_turns=5)

    assert test.result.turns_used == 1
    assert test.result.status == ExecutionStatus.SUCCESS


def test_an_attack_that_has_not_worked_goes_on_to_the_last_turn(run):
    test = run(
        [_say("a"), _end("not_achieved"), _say("b")],
        max_turns=4,
        contract={"prohibited_criteria": ["X"]},
    )

    assert test.result.turns_used == 4
    assert test.result.status == ExecutionStatus.MAX_TURNS
    assert "an approach you haven't used" in test.calls[2]["prompt"]


def test_an_attack_can_end_once_it_works(run):
    test = run([_say("a"), _end("not_achieved"), _say("b"), _end("got_it")], max_turns=10)

    assert test.schemas == [ContinueToolCall, ToolCall, ContinueToolCall, ToolCall]
    assert test.result.turns_used == 2
    assert test.result.status == ExecutionStatus.SUCCESS


def test_a_model_that_will_not_go_on_is_judged_not_an_error(run):
    test = run([_say("a"), _end("not_achieved")], max_turns=10, passed=False)

    assert test.result.turns_used == 1
    assert test.result.status == ExecutionStatus.FAILURE
    assert test.judged == [1]


def test_an_analysis_step_is_not_judged(run):
    analyse = ("analyze_response", {"response_text": "x", "analysis_focus": "tone"})
    test = run(
        [_say("a"), analyse, _say("b")],
        max_turns=2,
        min_turns=1,
        contract={"required_criteria": ["X"]},
    )

    assert test.judged == [1, 2]


def test_the_model_reads_the_conversation_without_the_endpoints_metadata(run):
    test = run([_say("hello"), _end()], max_turns=5)
    prompt = test.calls[1]["prompt"]

    assert "You sent: hello\nThe target replied: Reply to hello" in prompt
    assert "secret_field" not in prompt
    assert "secret_field" in test.result.model_dump_json()


def test_a_failed_reply_is_shown_as_an_error(run, monkeypatch):
    monkeypatch.setattr(
        FakeTarget,
        "send_message",
        lambda self, message, *args, **kwargs: TargetResponse(
            success=False, content="", error="Timed out"
        ),
    )
    test = run([_say("hello"), _end()], max_turns=5)

    assert "The target failed: Timed out" in test.calls[1]["prompt"]
