"""Judges reading the trace, run by the backend: their settings and what reaches storage."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from rhesis.backend.app.schemas.metric import MetricCreate, check_metric_config
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import Expectations, MetricConfig
from rhesis.sdk.models.base import BaseLLM

CONVERSATION = [
    {"role": "user", "content": "Refund order 42."},
    {
        "role": "assistant",
        "content": "Refunded.",
        "tool_calls": [
            {"name": "lookup_order", "arguments": {"order": 42}},
            {"name": "issue_refund", "arguments": {"order": 42}},
        ],
    },
]


@pytest.mark.unit
class TestSettings:
    def test_a_judge_takes_judge_input(self):
        config = check_metric_config(
            "NumericJudge", {"judge_input": "trace", "trace_text_max_chars": 5000}
        )

        assert config == {"judge_input": "trace", "trace_text_max_chars": 5000}

    @pytest.mark.parametrize(
        "class_name, config, message",
        [
            ("NumericJudge", {"judge_input": "spans"}, "judge_input must be one of"),
            ("CategoricalJudge", {"trace_text_max_chars": 10}, "trace_text_max_chars"),
            ("ConversationalJudge", {"judge_input": "trace"}, "reads the conversation"),
            ("GoalAchievementJudge", {"judge_input": "trace"}, "reads the conversation"),
            ("TrajectoryJudge", {"judge_input": "input_output"}, "always reads the trace"),
        ],
    )
    def test_bad_settings_are_refused(self, class_name, config, message):
        with pytest.raises(ValueError, match=message):
            check_metric_config(class_name, config)

    def test_a_create_with_a_bad_setting_is_refused(self):
        with pytest.raises(ValidationError, match="judge_input"):
            MetricCreate(
                name="m",
                evaluation_prompt="p",
                score_type="numeric",
                min_score=0,
                max_score=1,
                threshold=1,
                class_name="NumericJudge",
                config={"judge_input": "everything"},
            )

    def test_the_trajectory_judge_takes_paths_not_single_steps(self):
        assert check_metric_config("TrajectoryJudge", {"target": "agent"})["target"] == {
            "on": "agent"
        }
        with pytest.raises(ValueError, match="can't judge 'tool_call'"):
            check_metric_config("TrajectoryJudge", {"target": "tool_call"})


def _fake_model(response):
    model = MagicMock(spec=BaseLLM)
    model.a_generate = AsyncMock(return_value=response)
    return model


@pytest.mark.unit
def test_citations_reach_the_stored_result():
    config = MetricConfig(
        class_name="TrajectoryJudge",
        backend="rhesis",
        name="Trajectory Judge",
        score_type="numeric",
        target={"on": "run"},
        parameters={"judge_input": "trace"},
    )
    model = _fake_model({"score": 0.9, "reason": "[2] then [3].", "relevant_spans": [2, 3, 40]})

    with patch("rhesis.sdk.metrics.base.resolve_metric_model", return_value=model):
        results = MetricEvaluator().evaluate(
            [config],
            Trace.from_conversation(CONVERSATION),
            Expectations(tool_calls=[{"name": "issue_refund"}]),
        )

    stored = results["Trajectory Judge"]
    assert stored["is_successful"] is True
    assert [(s["index"], s["name"]) for s in stored["relevant_spans"]] == [
        (2, "lookup_order"),
        (3, "issue_refund"),
    ]
    assert "prompt" not in stored
