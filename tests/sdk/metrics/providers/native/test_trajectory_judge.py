"""The Trajectory Judge: a numeric judge of the path an agent took, reading the trace."""

from unittest.mock import AsyncMock, patch

import pytest
from trace_fixtures import conversation_trace, refund_trace, span, trace, turn

from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory
from rhesis.sdk.metrics.providers.native.rules import FieldRule
from rhesis.sdk.metrics.providers.native.tool_call_trajectory import ToolCallTrajectory
from rhesis.sdk.metrics.providers.native.trajectory_judge import (
    COMPARED_WITH_KEY,
    ComparedWith,
    TrajectoryJudge,
)
from rhesis.sdk.metrics.targets import ResultKey, TargetKind, check_target, supported_targets


def _run(judge, response, **kwargs):
    with patch.object(judge.model, "a_generate", new_callable=AsyncMock) as a_generate:
        a_generate.return_value = response
        result = judge.evaluate(**kwargs)
    return result, a_generate.call_args_list


def test_its_targets():
    assert supported_targets(TrajectoryJudge) == [
        TargetKind.TURN,
        TargetKind.CONVERSATION,
        TargetKind.RUN,
        TargetKind.AGENT,
    ]
    for single_step in ("tool_call", "retrieval", "model_call", "guardrail"):
        with pytest.raises(ValueError, match="can't judge"):
            check_target(TrajectoryJudge, single_step)


def test_its_defaults():
    judge = TrajectoryJudge()

    assert (judge.min_score, judge.max_score, judge.threshold) == (0.0, 1.0, 0.7)
    assert judge.reads_trace
    with pytest.raises(ValueError, match="always reads the trace"):
        TrajectoryJudge(judge_input="input_output")


def test_a_unit_without_steps_is_not_applicable():
    judge = TrajectoryJudge()
    result, calls = _run(judge, {}, trace=trace(turn("r", "hi", "hello")))

    assert calls == []
    assert result.details[ResultKey.NOT_APPLICABLE] is True
    assert "map tool_calls" in result.details[ResultKey.REASON]


def test_an_acceptable_path_the_exact_rule_fails():
    expected = {"tool_calls": [{"name": "issue_refund"}]}
    exact = ToolCallTrajectory(match="exact").evaluate(trace=refund_trace(), expectations=expected)
    result, calls = _run(
        TrajectoryJudge(),
        {"score": 0.9, "reason": "[3] checked first, then [4].", "relevant_spans": [3, 4]},
        trace=refund_trace(),
        expectations=expected,
    )

    assert exact.details["is_successful"] is False
    assert result.details["is_successful"] is True
    assert [s["index"] for s in result.details[ResultKey.RELEVANT_SPANS]] == [3, 4]
    prompt = calls[0].args[0]
    assert "Expected Tool Calls:" in prompt and '"issue_refund"' in prompt
    assert result.details[COMPARED_WITH_KEY] == ComparedWith.EXPECTED_TOOL_CALLS


def test_without_expected_calls_it_reads_the_criteria():
    result, calls = _run(
        TrajectoryJudge(evaluation_prompt="Refunds need a lookup first."),
        {"score": 0.2, "reason": "no lookup"},
        trace=refund_trace(),
    )

    assert "Expected Tool Calls:" not in calls[0].args[0]
    assert "Refunds need a lookup first." in calls[0].args[0]
    assert result.details["is_successful"] is False
    assert result.details[COMPARED_WITH_KEY] == ComparedWith.CRITERIA


def test_each_turn_is_held_to_its_own_expected_calls():
    _, calls = _run(
        TrajectoryJudge(target="turn"),
        {"score": 1.0, "reason": "ok"},
        trace=conversation_trace(),
        expectations={
            "replies": [
                {"tool_calls": [{"name": "lookup_order"}]},
                {"tool_calls": [{"name": "issue_refund"}]},
            ]
        },
    )

    prompts = sorted(call.args[0] for call in calls)
    assert len(prompts) == 2
    first = next(p for p in prompts if "[1] endpoint.invoke" in p)
    second = next(p for p in prompts if "[3] endpoint.invoke" in p)
    assert '"lookup_order"' in first.split("Evaluation Criteria")[0]
    assert '"issue_refund"' in second.split("Evaluation Criteria")[0]
    assert '"issue_refund"' not in first.split("Evaluation Criteria")[0]


def test_each_agent_names_its_span():
    _, calls = _run(
        TrajectoryJudge(target="agent"), {"score": 1.0, "reason": "ok"}, trace=refund_trace()
    )

    assert "The part of the trace to judge: [2] agent.invoke billing_agent" in calls[0].args[0]


def test_registered_in_the_factory():
    judge = RhesisMetricFactory().create("TrajectoryJudge", threshold=0.8, min_score=5)

    assert isinstance(judge, TrajectoryJudge)
    assert judge.threshold == 0.8 and judge.min_score == 0.0


def test_model_calls_per_unit():
    _, calls = _run(
        TrajectoryJudge(target="turn"),
        {"score": 1.0, "reason": "ok"},
        trace=conversation_trace(),
    )

    assert len(calls) == 2 * TrajectoryJudge.MODEL_CALLS_PER_UNIT
    assert ToolCallTrajectory.MODEL_CALLS_PER_UNIT == 0
    assert FieldRule.MODEL_CALLS_PER_UNIT == 0


def test_a_retrieval_counts_as_a_step():
    retrieved = trace(turn("r", "q", "a", children=[span("x", "retrieval", "docs")]))
    _, calls = _run(TrajectoryJudge(), {"score": 1.0, "reason": "ok"}, trace=retrieved)

    assert len(calls) == 1
