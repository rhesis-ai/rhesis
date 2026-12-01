"""Each native judge declares the model calls one unit costs, as a fake model counts them."""

from unittest.mock import AsyncMock, patch

import pytest
from trace_fixtures import conversation_trace, refund_trace

from rhesis.sdk.metrics.base import BaseMetric
from rhesis.sdk.metrics.providers.native.categorical_judge import CategoricalJudge
from rhesis.sdk.metrics.providers.native.conversational_judge import ConversationalJudge
from rhesis.sdk.metrics.providers.native.goal_achievement_judge import GoalAchievementJudge
from rhesis.sdk.metrics.providers.native.numeric_judge import NumericJudge


def _numeric(**kwargs):
    return NumericJudge(evaluation_prompt="p", min_score=0, max_score=1, threshold=0.5, **kwargs)


def _calls(metric, response, **kwargs):
    with patch.object(metric.model, "a_generate", new_callable=AsyncMock) as a_generate:
        a_generate.return_value = response
        metric.evaluate(**kwargs)
    return a_generate.call_args_list


@pytest.mark.parametrize(
    "make, response",
    [
        (lambda: _numeric(), {"score": 1.0, "reason": "ok"}),
        (lambda: _numeric(judge_input="trace"), {"score": 1.0, "reason": "ok"}),
        (
            lambda: CategoricalJudge(
                evaluation_prompt="p",
                categories=["a", "b"],
                passing_categories="a",
                requires_ground_truth=False,
            ),
            {"score": "a", "reason": "ok"},
        ),
    ],
)
def test_single_turn_judges_make_one_call_per_unit(make, response):
    judge = make()
    calls = _calls(judge, response, trace=refund_trace(), target="tool_call")

    assert judge.MODEL_CALLS_PER_UNIT == 1
    assert len(calls) == 2 * judge.MODEL_CALLS_PER_UNIT


@pytest.mark.parametrize("cls", [ConversationalJudge, GoalAchievementJudge])
def test_conversational_judges_make_one_call_per_unit(cls):
    judge = cls(evaluation_prompt="p", min_score=0, max_score=1, threshold=0.5)
    calls = _calls(
        judge,
        {"score": 1.0, "reason": "ok", "criteria_evaluations": []},
        trace=conversation_trace(),
        target="conversation",
    )

    assert len(calls) == judge.MODEL_CALLS_PER_UNIT == 1


def test_other_metrics_cannot_be_estimated():
    assert BaseMetric.MODEL_CALLS_PER_UNIT is None
