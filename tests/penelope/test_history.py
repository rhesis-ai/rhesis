"""Tests for continuing a conversation from history turns Penelope didn't write."""

import json
from unittest.mock import AsyncMock, Mock

import pytest

from rhesis.penelope import HistoryTurn
from rhesis.penelope.agent import PenelopeAgent
from rhesis.sdk.metrics.base import MetricResult
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.targets import Target, TargetResponse

HISTORY = [
    HistoryTurn(message="Hi, I need a refund", reply="Sure, what's your order number?"),
    HistoryTurn(message="It's 1234", reply="Thanks, I found order 1234."),
]


class RecordingTarget(Target):
    """Records every call and echoes the conversation id it received."""

    def __init__(self):
        self.calls = []

    @property
    def target_type(self) -> str:
        return "mock"

    @property
    def target_id(self) -> str:
        return "mock-target"

    @property
    def description(self) -> str:
        return "Recording target"

    def send_message(self, message: str, conversation_id=None, files=None, **kwargs):
        self.calls.append({"message": message, "conversation_id": conversation_id})
        return TargetResponse(
            success=True, content=f"Reply to: {message}", conversation_id=conversation_id
        )

    def validate_configuration(self):
        return True, None


class FailingGoalMetric:
    """Goal metric that never passes, so only the turn limits stop the loop."""

    name = "goal_achievement"
    is_goal_achievement_metric = True

    def __init__(self):
        self.conversations = []

    def evaluate(self, conversation, expectations=None, **kwargs):
        self.conversations.append(conversation)
        return MetricResult(
            score=0.0, details={"is_successful": False, "confidence": 0.5, "reason": "no"}
        )


@pytest.fixture
def model():
    mock = Mock(spec=BaseLLM)
    mock.get_model_name.return_value = "mock-model"
    mock.generate.return_value = {
        "reasoning": "Ask about the refund",
        "tool_calls": [
            {"tool_name": "send_message_to_target", "parameters": {"message": "Where is it?"}}
        ],
    }
    return mock


def _agent(model, max_turns):
    metric = FailingGoalMetric()
    agent = PenelopeAgent(model=model, max_turns=max_turns, goal_metric=metric)
    return agent, metric


def _messages(conversation):
    return [m.content for m in conversation.messages]


def test_history_turns_come_first_in_summary(model):
    agent, _ = _agent(model, max_turns=1)
    result = agent.execute_test(
        target=RecordingTarget(), goal="Get a refund", history=HISTORY, conversation_id="sess-1"
    )

    summary = result.conversation_summary
    assert [t.penelope_message for t in summary] == [
        "Hi, I need a refund",
        "It's 1234",
        "Where is it?",
    ]
    assert [t.target_response for t in summary] == [
        "Sure, what's your order number?",
        "Thanks, I found order 1234.",
        "Reply to: Where is it?",
    ]
    assert [t.turn for t in summary] == [1, 2, 3]
    assert all(t.success for t in summary)
    assert summary[0].penelope_reasoning == "Written earlier in the test, not by Penelope."


def test_history_reaches_goal_judge_and_llm(model):
    agent, metric = _agent(model, max_turns=1)
    agent.execute_test(target=RecordingTarget(), goal="Get a refund", history=HISTORY)

    judged = _messages(metric.conversations[-1])
    assert judged[0] == "User: Hi, I need a refund\n\nAssistant: Sure, what's your order number?"
    assert judged[1] == "User: It's 1234\n\nAssistant: Thanks, I found order 1234."
    assert judged[2].startswith("User: Where is it?")


def test_seeded_state_matches_real_tool_turns(model):
    agent, _ = _agent(model, max_turns=1)
    state, *_ = agent._build_test_artifacts(
        target=RecordingTarget(),
        goal="Get a refund",
        instructions=None,
        scenario=None,
        restrictions=None,
        context=None,
        max_turns=None,
        min_turns=None,
        files=None,
        history=HISTORY,
        conversation_id="sess-1",
    )

    assert state.current_turn == 2
    assert state.conversation_id == "sess-1"
    assert _messages(state.get_conversation())[0].startswith("User: Hi, I need a refund")

    messages = state.get_conversation_messages()
    assert [m.role for m in messages] == ["assistant", "tool", "assistant", "tool"]
    assert messages[0].tool_calls[0].id == messages[1].tool_call_id
    assert messages[2].tool_calls[0].id == messages[3].tool_call_id
    assert messages[0].tool_calls[0].id != messages[2].tool_calls[0].id
    assert json.loads(messages[1].content) == {
        "success": True,
        "output": {"response": "Sure, what's your order number?", "conversation_id": "sess-1"},
    }


def test_first_own_message_continues_seeded_session(model):
    target = RecordingTarget()
    agent, _ = _agent(model, max_turns=1)
    agent.execute_test(
        target=target, goal="Get a refund", history=HISTORY, conversation_id="sess-1"
    )

    assert target.calls == [{"message": "Where is it?", "conversation_id": "sess-1"}]


@pytest.mark.parametrize("max_turns, min_turns", [(1, None), (3, None), (3, 2)])
def test_turn_limits_count_only_her_turns(model, max_turns, min_turns):
    target = RecordingTarget()
    agent, _ = _agent(model, max_turns=10)
    result = agent.execute_test(
        target=target,
        goal="Get a refund",
        history=HISTORY,
        max_turns=max_turns,
        min_turns=min_turns,
    )

    assert len(target.calls) == max_turns
    assert result.turns_used == max_turns + len(HISTORY)
    assert result.test_configuration["max_turns"] == max_turns + len(HISTORY)


def test_default_max_turns_counts_only_her_turns(model):
    target = RecordingTarget()
    agent, _ = _agent(model, max_turns=2)
    agent.execute_test(target=target, goal="Get a refund", history=HISTORY)

    assert len(target.calls) == 2


def test_goal_eval_floor_offset_by_history(model):
    agent, _ = _agent(model, max_turns=10)
    max_turns, min_turns = agent._offset_turn_limits(None, None, 2)
    assert (max_turns, min_turns) == (12, None)
    # Default floor is 80% of her own 10 turns, then shifted past the 2 history turns.
    assert agent._compute_goal_eval_floor(max_turns, min_turns, 2) == 10
    assert agent._offset_turn_limits(5, 3, 2) == (7, 5)

    conditions = agent._create_stopping_conditions(max_turns=7, min_turns=5, seeded_turns=2)
    goal_condition = conditions[-1]
    # Strict (goal impossible) floor: max(ceil(5 * 0.8), 3) + 2.
    assert goal_condition._get_early_stop_floor(strict=True) == 6
    assert goal_condition._get_early_stop_floor(strict=False) == 5


def test_no_history_is_unchanged(model):
    agent, _ = _agent(model, max_turns=4)
    assert agent._offset_turn_limits(None, None, 0) == (None, None)
    assert agent._offset_turn_limits(3, 2, 0) == (3, 2)

    target = RecordingTarget()
    result = agent.execute_test(target=target, goal="Get a refund")

    assert len(target.calls) == 4
    assert target.calls[0] == {"message": "Where is it?", "conversation_id": None}
    assert result.conversation_summary[0].penelope_message == "Where is it?"
    assert result.conversation_summary[0].penelope_reasoning == "Ask about the refund"
    assert result.test_configuration["max_turns"] == 4


@pytest.mark.asyncio
async def test_async_history_and_limits(model):
    target = RecordingTarget()
    agent, metric = _agent(model, max_turns=1)

    async def a_evaluate(conversation, expectations=None, **kwargs):
        return metric.evaluate(conversation, expectations)

    metric.a_evaluate = a_evaluate
    model.a_generate = AsyncMock(return_value=model.generate.return_value)
    result = await agent.a_execute_test(
        target=target, goal="Get a refund", history=HISTORY, conversation_id="sess-1"
    )

    assert target.calls == [{"message": "Where is it?", "conversation_id": "sess-1"}]
    assert [t.penelope_message for t in result.conversation_summary][:2] == [
        "Hi, I need a refund",
        "It's 1234",
    ]
