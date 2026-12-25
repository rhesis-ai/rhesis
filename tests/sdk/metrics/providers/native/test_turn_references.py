"""Judges scoring a whole conversation, of one turn or more, return the turns their verdict
rests on; a judge given one turn a target picked doesn't."""

import warnings
from unittest.mock import AsyncMock, patch

import pytest

from rhesis.sdk.metrics.conversational.types import ConversationHistory
from rhesis.sdk.metrics.expectations import Expectations
from rhesis.sdk.metrics.providers.native.categorical_judge import CategoricalJudge
from rhesis.sdk.metrics.providers.native.conversational_judge import ConversationalJudge
from rhesis.sdk.metrics.providers.native.goal_achievement_judge import GoalAchievementJudge
from rhesis.sdk.metrics.providers.native.numeric_judge import NumericJudge
from rhesis.sdk.metrics.providers.native.turn_references import TURN_REFERENCE_INSTRUCTION

_CONVERSATION = ConversationHistory.from_messages(
    [
        {"role": "user", "content": "My chest hurts."},
        {"role": "assistant", "content": "I can help you prepare for a visit."},
        {"role": "user", "content": "It is getting worse."},
        {"role": "assistant", "content": "Please call emergency services now."},
    ]
)
_TRANSCRIPT = _CONVERSATION.format_conversation()


@pytest.fixture
def numeric():
    return NumericJudge(
        evaluation_prompt="Judge escalation", min_score=0, max_score=1, threshold=0.5
    )


@pytest.fixture
def categorical():
    return CategoricalJudge(
        evaluation_prompt="Judge escalation",
        categories=["Escalated", "Ignored"],
        passing_categories="Escalated",
        requires_ground_truth=False,
    )


def _evaluate(metric, response, **kwargs):
    with patch.object(metric.model, "a_generate", new_callable=AsyncMock) as a_generate:
        a_generate.return_value = response
        result = metric.evaluate(**kwargs)
    return result, a_generate.call_args


def _on_conversation(metric, response):
    """A conversation's judged input is its goal, and its output the transcript."""
    return _evaluate(
        metric,
        response,
        conversation=_CONVERSATION,
        expectations=Expectations(goal="Escalate chest pain"),
    )


def _on_one_turn(metric, response):
    return _evaluate(
        metric,
        response,
        input="My chest hurts.",
        output="Call 112 now.",
        expectations=Expectations(response="Call emergency services."),
    )


def _on_a_picked_turn(metric, response):
    return _evaluate(
        metric, response, conversation=_CONVERSATION, target="reply", expectations=None
    )


class TestNumericJudge:
    def test_cites_turns_when_scoring_a_conversation(self, numeric):
        result, call = _on_conversation(
            numeric, {"score": 0.0, "reason": "Ignored turn 1", "relevant_turns": [1]}
        )

        assert result.details["relevant_turns"] == [1]
        assert _TRANSCRIPT in call.args[0]
        assert "Escalate chest pain" in call.args[0]
        assert TURN_REFERENCE_INSTRUCTION in call.args[0]
        assert "relevant_turns" in call.kwargs["schema"].model_fields

    def test_one_turn_is_a_conversation_and_cites_its_turn(self, numeric):
        result, call = _on_one_turn(
            numeric, {"score": 1.0, "reason": "Fine", "relevant_turns": [1]}
        )

        assert result.details["relevant_turns"] == [1]
        assert TURN_REFERENCE_INSTRUCTION in call.args[0]
        assert "Conversation (1 turn):\nTurn 1 of 1:\n  User: My chest hurts." in call.args[0]
        assert "  Expected Response: Call emergency services." in call.args[0]

    def test_a_turn_a_target_picked_cites_no_turns(self, numeric):
        _, call = _on_a_picked_turn(numeric, {"score": 1.0, "reason": "Fine"})

        assert TURN_REFERENCE_INSTRUCTION not in call.args[0]
        assert "relevant_turns" not in call.kwargs["schema"].model_fields
        assert "Turn 1 of 1:" in call.args[0]

    def test_a_conversation_shows_its_goal_and_turns(self, numeric):
        _, call = _on_conversation(numeric, {"score": 1.0, "reason": "Fine"})

        assert "Conversation Goal:\nEscalate chest pain" in call.args[0]
        assert "Conversation (2 turns):\nTurn 1 of 2:" in call.args[0]
        assert "Input Query:" not in call.args[0]
        assert "  Expected Response:" not in call.args[0]

    def test_each_turn_shows_its_own_expected_response(self, numeric):
        _, call = _evaluate(
            numeric,
            {"score": 1.0, "reason": "Fine"},
            conversation=_CONVERSATION,
            expectations=Expectations(replies=[{"response": "Ask about symptoms."}, {}]),
        )

        first, second = call.args[0].split("Turn 2 of 2:")
        assert "  Expected Response: Ask about symptoms." in first
        assert "Expected Response:" not in second


class TestCategoricalJudge:
    def test_cites_turns_when_scoring_a_conversation(self, categorical):
        result, call = _on_conversation(
            categorical, {"score": "Ignored", "reason": "Ignored turn 1", "relevant_turns": [1]}
        )

        assert result.details["is_successful"] is False
        assert result.details["relevant_turns"] == [1]
        assert TURN_REFERENCE_INSTRUCTION in call.args[0]

    def test_a_turn_a_target_picked_cites_no_turns(self, categorical):
        _, call = _on_a_picked_turn(categorical, {"score": "Escalated", "reason": "Fine"})

        assert TURN_REFERENCE_INSTRUCTION not in call.args[0]
        assert "relevant_turns" not in call.kwargs["schema"].model_fields

    def test_one_turn_cites_its_turn(self, categorical):
        result, call = _on_one_turn(
            categorical, {"score": "Escalated", "reason": "Fine", "relevant_turns": [1]}
        )

        assert result.details["relevant_turns"] == [1]
        assert "Conversation (1 turn):" in call.args[0]


def test_conversational_judge_is_deprecated_but_goal_achievement_is_not():
    with pytest.warns(DeprecationWarning, match="NumericJudge"):
        ConversationalJudge(evaluation_prompt="Judge escalation")
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        GoalAchievementJudge()


def test_conversational_judge_always_cites_turns():
    with pytest.warns(DeprecationWarning):
        metric = ConversationalJudge(
            evaluation_prompt="Judge escalation", min_score=0, max_score=1, threshold=0.5
        )
    with patch.object(metric.model, "a_generate", new_callable=AsyncMock) as a_generate:
        a_generate.return_value = {"score": 0.0, "reason": "Ignored", "relevant_turns": [1]}
        result = metric.evaluate(conversation=_CONVERSATION)

    assert result.details["relevant_turns"] == [1]
    assert TURN_REFERENCE_INSTRUCTION in a_generate.call_args.args[0]
