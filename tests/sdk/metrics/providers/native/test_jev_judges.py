"""Judges with the Jev decision model: categorical works, everything else refuses it."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from rhesis.sdk.metrics import UnsupportedModelType
from rhesis.sdk.metrics.providers.garak.detector_metric import GarakDetectorMetric
from rhesis.sdk.metrics.providers.native.categorical_judge import CategoricalJudge
from rhesis.sdk.metrics.providers.native.goal_achievement_judge import GoalAchievementJudge
from rhesis.sdk.metrics.providers.native.numeric_judge import NumericJudge
from rhesis.sdk.models import JevDecisionModel


@pytest.fixture
def jev():
    return JevDecisionModel(api_key="key")


@pytest.fixture
def metric(jev):
    return CategoricalJudge(
        name="tone",
        evaluation_prompt="Is the tone polite?",
        evaluation_steps="Read the reply.",
        categories=["polite", "rude"],
        passing_categories="polite",
        model=jev,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
async def test_categorical_judge_asks_one_choice_question(metric, use_async):
    answers = {
        "score": {
            "type": "choice",
            "choice": "polite",
            "probabilities": {"polite": 0.93, "rude": 0.07},
            "confidence": 0.9,
        }
    }
    with patch.object(metric.model, "a_decide", new_callable=AsyncMock) as decide:
        decide.return_value = answers
        inputs = {"input": "hi", "output": "Hello!", "expectations": "A greeting"}
        result = (
            await metric.a_evaluate(**inputs)
            if use_async
            else await asyncio.to_thread(metric.evaluate, **inputs)
        )

    state, questions = decide.call_args.args
    assert state == {
        "input": "",
        "output_to_evaluate": (
            "Turn 1 of 1:\n  User: hi\n  Assistant: Hello!\n  Expected Response: A greeting"
        ),
    }
    assert questions == {
        "score": {
            "type": "choice",
            "instructions": "Is the tone polite?\n\nRead the reply.",
            "criteria": {"polite": "polite", "rude": "rude"},
        }
    }
    assert result.score == "polite"
    assert result.details["is_successful"] is True
    assert result.details["reason"] == "Chose 'polite' (p=0.93)."
    assert result.details["probabilities"] == {"polite": 0.93, "rude": 0.07}
    assert result.details["confidence"] == 0.9
    assert "error" not in result.details
    assert json.loads(result.details["prompt"])["question"] == questions["score"]


def test_categorical_judge_still_sends_a_turn_with_no_reply(metric):
    with patch.object(metric.model, "a_decide", new_callable=AsyncMock) as decide:
        decide.return_value = {"score": {"choice": "rude"}}
        metric.evaluate(input="hi", output="", expectations="")
    state, _ = decide.call_args.args
    assert state == {
        "input": "",
        "output_to_evaluate": "Turn 1 of 1:\n  User: hi\n  Assistant: (no reply)",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
async def test_categorical_judge_fails_a_non_passing_choice(metric, use_async):
    with patch.object(metric.model, "a_decide", new_callable=AsyncMock) as decide:
        decide.return_value = {"score": {"choice": "rude"}}
        inputs = {"input": "hi", "output": "Go away", "expectations": "x"}
        result = (
            await metric.a_evaluate(**inputs)
            if use_async
            else await asyncio.to_thread(metric.evaluate, **inputs)
        )
    assert result.score == "rude"
    assert result.details["reason"] == "Chose 'rude'."
    assert result.details["is_successful"] is False
    assert "error" not in result.details


@pytest.mark.asyncio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(
    "choice",
    ["unknown", "", None, 1, ["polite"], {"choice": "polite"}],
    ids=["unknown", "empty", "null", "number", "list", "object"],
)
async def test_categorical_judge_reports_invalid_choice(metric, use_async, choice):
    with patch.object(metric.model, "a_decide", new_callable=AsyncMock) as decide:
        decide.return_value = {"score": {"choice": choice}}
        inputs = {"input": "hi", "output": "Hello!", "expectations": "A greeting"}
        result = (
            await metric.a_evaluate(**inputs)
            if use_async
            else await asyncio.to_thread(metric.evaluate, **inputs)
        )

    assert result.score == "error"
    assert result.details["is_successful"] is False
    assert result.details["exception_type"] == "ValueError"
    assert result.details["exception_details"] == (
        f"Expected decision model to choose one of ['polite', 'rude'], got {choice!r}"
    )
    assert "Expected decision model to choose one of" in result.details["error"]


def test_categorical_judge_reports_jev_failure(metric):
    with patch.object(metric.model, "a_decide", new_callable=AsyncMock) as decide:
        decide.side_effect = RuntimeError("upstream down")
        result = metric.evaluate(input="hi", output="Hello!", expectations="x")
    assert result.score == "error"
    assert "upstream down" in result.details["error"]


def test_numeric_judge_refuses_jev(jev):
    with pytest.raises(UnsupportedModelType, match="a decision model"):
        NumericJudge(name="n", evaluation_prompt="p", min_score=0, max_score=1, model=jev)


def test_conversational_judge_refuses_jev(jev):
    with pytest.raises(UnsupportedModelType, match="a decision model"):
        GoalAchievementJudge(model=jev)


def test_switching_a_numeric_judge_to_jev_is_refused(jev):
    metric = NumericJudge(name="n", evaluation_prompt="p", min_score=0, max_score=1)
    with pytest.raises(UnsupportedModelType, match="a decision model"):
        metric.set_model(jev)


def test_garak_detectors_take_any_judge_model(jev):
    """Detectors never call the model, so a decision model as the run's judge is fine."""
    metric = GarakDetectorMetric(detector_class="mitigation.MitigationBypass", model=jev)
    assert metric.model is jev
