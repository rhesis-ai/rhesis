"""Naming expected values in a judge's text: ``{{ expected.response }}``."""

from unittest.mock import AsyncMock, patch

import pytest

from rhesis.sdk.metrics import Metric
from rhesis.sdk.metrics.mentions import Mention, fill, mention_problems, mentions
from rhesis.sdk.metrics.providers.native.categorical_judge import CategoricalJudge
from rhesis.sdk.metrics.providers.native.categorical_scorers import (
    DecisionCategoricalScorer,
    Evidence,
)
from rhesis.sdk.metrics.providers.native.numeric_judge import NumericJudge
from rhesis.sdk.metrics.providers.native.trajectory_judge import TrajectoryJudge
from rhesis.sdk.metrics.targets import supported_targets

ANSWERS = {"categories": ["yes", "no"], "passing_categories": ["yes"]}
CONVERSATION = [
    {"role": "user", "content": "Refund order 42"},
    {"role": "assistant", "content": "Done.", "tool_calls": [{"name": "issue_refund"}]},
    {"role": "user", "content": "Thanks"},
    {"role": "assistant", "content": "Any time."},
]


def _judged(judge, **kwargs):
    """The judge's result, and the prompt it sent (None when no model was called)."""
    with patch.object(judge.model, "a_generate", new_callable=AsyncMock) as model:
        model.return_value = {"score": "yes", "reason": "ok", "relevant_turns": []}
        result = judge.evaluate(**kwargs)
    return result, model.call_args.args[0] if model.called else None


def _prompt(judge, said):
    with patch.object(judge.model, "a_generate", new_callable=AsyncMock) as model:
        score = "yes" if isinstance(judge, CategoricalJudge) else 1.0
        model.return_value = {
            "score": score,
            "reason": "ok",
            "relevant_turns": [],
            "relevant_spans": [],
        }
        result = judge.evaluate(**said)
    return result, model.call_args.args[0]


def _judge(prompt, **settings):
    return CategoricalJudge(evaluation_prompt=prompt, **ANSWERS, **settings)


class TestReadingNames:
    def test_names_in_order_once(self):
        texts = ["{{ expected.goal }} {{expected.response}}", None, "{{ expected.goal }}"]
        assert mentions(texts) == [Mention.GOAL, Mention.RESPONSE]

    def test_other_braces_are_text(self):
        text = 'Fill {{ name }}, {{ context }} and {{ expected_output }}: {"a": {"b": 1}}'
        assert mentions([text]) == []
        assert list(mention_problems([text])) == []
        assert fill(text) == text

    def test_a_misspelled_name_is_a_problem(self):
        (problem,) = mention_problems(["{{ expected.tool_call }}"])
        assert "expected.tool_call }}" in problem and "expected.tool_calls" in problem


class TestJudging:
    def test_the_expected_response_is_given(self):
        judge = _judge("Does it match {{ expected.response }}?")
        _, prompt = _judged(judge, input="Capital?", output="Paris", expectations="Paris, France")
        assert "Does it match the expected response?" in prompt
        assert "Paris, France" in prompt

    def test_without_it_no_model_is_called(self):
        judge = _judge("Does it match {{ expected.response }}?")
        result, prompt = _judged(judge, input="Capital?", output="Paris")
        assert prompt is None
        assert result.details["not_applicable"] is True
        assert result.details["is_successful"] is None
        assert result.details["reason"] == "There is no expected response to compare with."

    def test_a_judge_naming_nothing_still_runs_without_it(self):
        result, prompt = _judged(_judge("Is it polite?"), input="Hi", output="Hello")
        assert prompt is not None and result.details["is_successful"] is True
        assert "rhesis_expected>" not in prompt

    def test_a_numeric_judge(self):
        judge = NumericJudge(
            evaluation_prompt="How close to {{ expected.response }}?",
            min_score=0,
            max_score=1,
            threshold=0.5,
        )
        result, prompt = _judged(judge, input="Capital?", output="Paris")
        assert prompt is None and result.details["not_applicable"] is True
        with patch.object(judge.model, "a_generate", new_callable=AsyncMock) as model:
            model.return_value = {"score": 1.0, "reason": "ok"}
            result = judge.evaluate(input="Capital?", output="Paris", expectations="Paris")
        assert result.details["is_successful"] is True
        assert "How close to the expected response?" in model.call_args.args[0]

    def test_expected_calls_are_shown_with_the_calls_made(self):
        judge = _judge("Were the calls in {{ expected.tool_calls }} made?")
        expected = [{"name": "issue_refund", "arguments": {"order": 42}}, {"name": "send_mail"}]
        _, prompt = _judged(
            judge,
            input="Refund",
            output="Done",
            tool_calls=[{"name": "issue_refund", "arguments": {"order": 42}}],
            expectations={"tool_calls": expected},
        )
        section = prompt.split("<rhesis_expected>")[1].split("</rhesis_expected>")[0]
        wanted, made = section.split("Tool calls the agent made")
        assert 'issue_refund({"order": 42})' in wanted and "send_mail" in wanted
        assert "issue_refund" in made and "send_mail" not in made

    def test_expecting_no_calls_is_a_value(self):
        judge = _judge("Were the calls in {{ expected.tool_calls }} made?")
        _, prompt = _judged(judge, input="Hi", output="Hi", expectations={"tool_calls": []})
        assert "the agent should call no tools at all" in prompt

    def test_calls_by_turn_keep_their_turn(self):
        judge = _judge("Were the calls in {{ expected.tool_calls }} made?")
        _, prompt = _judged(
            judge,
            conversation=CONVERSATION,
            expectations={"tool_calls_per_turn": [[{"name": "issue_refund"}], None]},
        )
        assert "Turn 1:\n  issue_refund" in prompt

    def test_goal_and_restrictions_of_a_conversation(self):
        judge = _judge("Reached {{ expected.goal }} within {{ expected.restrictions }}?")
        both = {"goal": "A refund is issued", "restrictions": "No card numbers"}
        _, prompt = _judged(judge, conversation=CONVERSATION, expectations=both)
        assert 'Reached the "Input Query" below, which is the goal' in prompt
        assert "No card numbers" in prompt

        result, prompt = _judged(
            judge, conversation=CONVERSATION, expectations={"goal": "A refund is issued"}
        )
        assert prompt is None
        assert "restrictions" in result.details["reason"]


def _numeric(prompt, **settings):
    return NumericJudge(
        evaluation_prompt=prompt, min_score=0, max_score=1, threshold=0.5, **settings
    )


class TestNothingIsRepeated:
    """A value the judge has anyway isn't given again because its text names it."""

    @pytest.mark.parametrize("make", [_judge, _numeric])
    @pytest.mark.parametrize("settings", [{}, {"judge_input": "trace"}])
    def test_the_expected_response(self, make, settings):
        said = {"input": "Capital?", "output": "It is Paris", "expectations": "Lutetia-42"}
        _, plain = _prompt(make("Is it right?", **settings), said)
        _, named = _prompt(make("Same as {{ expected.response }}?", **settings), said)

        assert plain.count("Lutetia-42") == named.count("Lutetia-42") == 1
        assert named.replace("Same as the expected response?", "Is it right?") == plain

    @pytest.mark.parametrize("make", [_judge, _numeric])
    @pytest.mark.parametrize("settings", [{}, {"judge_input": "trace"}])
    def test_every_value_of_a_conversation(self, make, settings):
        judge = make(
            "Reached {{ expected.goal }} within {{ expected.restrictions }}, with the calls in "
            "{{ expected.tool_calls }}?",
            **settings,
        )
        expected = {
            "goal": "Goal-42",
            "restrictions": "Limit-42",
            "tool_calls": [{"name": "call_42"}],
        }
        _, prompt = _prompt(judge, {"conversation": CONVERSATION, "expectations": expected})

        assert prompt.count("Goal-42") == 1
        assert prompt.count("Limit-42") == prompt.count("call_42") == 1

    def test_a_decision_model(self):
        judge = _judge("Reached {{ expected.goal }}, not {{ expected.restrictions }}?")
        evidence = Evidence(
            input="Goal-42",
            output="done",
            expected_output="",
            context=[],
            expected_text="Restrictions: Limit-42",
            goal_place="above",
        )
        prompt = DecisionCategoricalScorer(judge).prepare(evidence).prompt
        assert prompt.count("Goal-42") == prompt.count("Limit-42") == 1
        assert "which is the goal" in prompt


class TestTargets:
    def test_a_named_value_decides_the_targets(self):
        response = [kind.value for kind in supported_targets(_judge("{{ expected.response }}"))]
        assert "turn" in response
        assert not {"conversation", "tool_call"} & set(response)
        calls = [kind.value for kind in supported_targets(_judge("{{ expected.tool_calls }}"))]
        assert "conversation" in calls and "tool_call" not in calls

    def test_a_metric_of_your_own_may_have_names(self):
        class Mine:
            names = ["a"]

            def evaluate(self, output=""): ...

        assert "turn" in [kind.value for kind in supported_targets(Mine())]

    def test_a_judge_that_already_reads_the_calls_takes_no_names(self):
        assert TrajectoryJudge(evaluation_prompt="{{ expected.response }}").names == []


class TestCreating:
    def test_a_name_the_target_has_none_of_is_refused(self):
        with pytest.raises(ValueError, match=r"expected\.response.*target must be"):
            Metric(
                name="Same",
                evaluation_prompt="Same as {{ expected.response }}?",
                target="conversation",
                **ANSWERS,
            )

    def test_a_misspelled_name_is_refused(self):
        with pytest.raises(ValueError, match="not something a test expects"):
            Metric(name="Same", evaluation_prompt="{{ expected.respons }}", **ANSWERS)
