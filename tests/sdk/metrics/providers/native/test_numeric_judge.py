import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from rhesis.sdk.metrics.base import (
    MetricResult,
    MetricType,
    ScoreType,
    ThresholdOperator,
)
from rhesis.sdk.metrics.providers.native.numeric_judge import (
    NumericJudge,
    NumericJudgeConfig,
)


@pytest.fixture
def metric():
    return NumericJudge(
        name="test_metric",
        description="test_description",
        evaluation_prompt="test_prompt",
        evaluation_steps="test_steps",
        reasoning="test_reasoning",
        evaluation_examples="test_examples",
        metric_type="rag",
        min_score=1,
        max_score=10,
        threshold=5,
    )


def test_numeric_judge__init__(metric):
    assert metric.evaluation_prompt == "test_prompt"
    assert metric.evaluation_steps == "test_steps"
    assert metric.reasoning == "test_reasoning"
    assert metric.evaluation_examples == "test_examples"
    assert metric.name == "test_metric"
    assert metric.description == "test_description"
    assert metric.metric_type == MetricType.RAG
    assert metric.score_type == ScoreType.NUMERIC


def test_validate_score_range():
    NumericJudgeConfig(min_score=1, max_score=10)

    with pytest.raises(ValueError):
        NumericJudgeConfig(min_score=1, max_score=None)
    with pytest.raises(ValueError):
        NumericJudgeConfig(min_score=None, max_score=1)
    with pytest.raises(ValueError):
        NumericJudgeConfig(min_score=1, max_score=1)

    with pytest.raises(ValueError):
        NumericJudgeConfig(min_score=10, max_score=1)


def test_set_score_parameters():
    config = NumericJudgeConfig(min_score=1, max_score=10, threshold=5)
    assert config.min_score == 1
    assert config.max_score == 10
    assert config.threshold == 5

    config = NumericJudgeConfig(min_score=1, max_score=10, threshold=None)
    assert config.min_score == 1
    assert config.max_score == 10
    assert config.threshold == 5.5

    with pytest.raises(ValueError):
        NumericJudgeConfig(min_score=1, max_score=10, threshold=11)


def test_evaluate_score(metric):
    metric.threshold_operator = ThresholdOperator.GREATER_THAN_OR_EQUAL
    metric.threshold = 5
    assert metric._evaluate_score(5) is True
    assert metric._evaluate_score(4) is False
    assert metric._evaluate_score(6) is True

    metric.threshold_operator = ThresholdOperator.LESS_THAN_OR_EQUAL
    metric.threshold = 5
    assert metric._evaluate_score(5) is True
    assert metric._evaluate_score(4) is True
    assert metric._evaluate_score(6) is False


def test_to_config(metric):
    metric.threshold_operator = ThresholdOperator.GREATER_THAN_OR_EQUAL
    config = metric.to_config()
    assert config.min_score == 1
    assert config.max_score == 10
    assert config.threshold == 5
    assert config.threshold_operator == ThresholdOperator.GREATER_THAN_OR_EQUAL


def test_evaluate_successful_evaluation(metric):
    """Test successful evaluation with valid LLM response and passing score."""
    # Set up metric parameters
    metric.min_score = 0.0
    metric.max_score = 10.0
    metric.threshold = 5.0
    metric.threshold_operator = ThresholdOperator.GREATER_THAN_OR_EQUAL

    with patch.object(metric.model, "a_generate", new_callable=AsyncMock) as mock_a_generate:
        mock_a_generate.return_value = {
            "score": 7.5,
            "reason": "The output demonstrates good understanding and accuracy",
        }

        # Call evaluate method
        result = metric.evaluate(
            input="What is the capital of France?",
            output="Paris is the capital of France",
            expectations="Paris",
            context=["France is a country in Europe"],
        )

        # Verify the result
        assert isinstance(result, MetricResult)
        assert result.score == 7.5
        assert result.details["score"] == 7.5
        assert result.details["reason"] == "The output demonstrates good understanding and accuracy"
        assert result.details["is_successful"] is True
        assert result.details["score_type"] == "numeric"
        assert result.details["min_score"] == 0.0
        assert result.details["max_score"] == 10.0
        assert result.details["threshold"] == 5.0
        assert result.details["threshold_operator"] == ThresholdOperator.GREATER_THAN_OR_EQUAL.value
        assert "prompt" in result.details

        # Verify model was called with correct parameters
        mock_a_generate.assert_called_once()
        call_args = mock_a_generate.call_args
        assert "schema" in call_args.kwargs


def test_evaluate_error_handling(metric):
    """Test error handling when LLM evaluation fails."""
    # Set up metric parameters
    metric.min_score = 0.0
    metric.max_score = 10.0
    metric.threshold = 5.0
    metric.threshold_operator = ThresholdOperator.GREATER_THAN_OR_EQUAL

    with patch.object(metric.model, "a_generate", new_callable=AsyncMock) as mock_a_generate:
        mock_a_generate.side_effect = Exception("LLM service unavailable")

        # Call evaluate method
        result = metric.evaluate(
            input="What is the capital of France?",
            output="Paris is the capital of France",
            expectations="Paris",
            context=["France is a country in Europe"],
        )

        # Verify error handling
        assert isinstance(result, MetricResult)
        assert result.score == 0.0  # Default error score for numeric metrics
        assert result.details["is_successful"] is False
        assert result.details["score_type"] == "numeric"
        assert result.details["min_score"] == 0.0
        assert result.details["max_score"] == 10.0
        assert result.details["threshold"] == 5.0
        assert result.details["threshold_operator"] == ThresholdOperator.GREATER_THAN_OR_EQUAL.value
        assert "error" in result.details
        assert "exception_type" in result.details
        assert "exception_details" in result.details
        assert "prompt" in result.details


def test_from_config_to_config(metric):
    config1 = metric.to_config()
    metric2 = NumericJudge.from_config(config1)
    config2 = metric2.to_config()
    assert config1 == config2


# ============================================================================
# Single-turn template: tool_calls, metadata, context rendering
# ============================================================================


def test_a_reply_of_several_paragraphs_is_marked_as_one(metric):
    """Without marks, a judge takes a later paragraph for a part of its instructions."""
    reply = "No, you cannot.\n\nRule: up to 5 games at once."
    expected = "No.\n\nThe limit is 5."

    prompt = metric._get_prompt_template("Six games?", reply, expected)

    assert f"<rhesis_content>\n{reply}\n</rhesis_content>" in prompt
    assert f"<rhesis_expected_response>\n{expected}\n</rhesis_expected_response>" in prompt


def test_prompt_template_includes_tool_calls(metric):
    """Tool Calls section appears in the prompt when tool_calls_text is provided."""
    prompt = metric._get_prompt_template(
        input="What tools were used?",
        output="I called the search API.",
        expected_output="Used search API",
        context=["some context"],
        tool_calls_text='[\n  {"name": "search"}\n]',
    )
    assert "Tool Calls:" in prompt
    assert '"name": "search"' in prompt


def test_prompt_template_excludes_tool_calls_when_absent(metric):
    """Tool Calls section is absent from the prompt when tool_calls_text is None."""
    prompt = metric._get_prompt_template(
        input="Hello",
        output="Hi",
        expected_output="Hi",
        context=[],
    )
    assert "Tool Calls:" not in prompt


def test_prompt_template_includes_metadata(metric):
    """Response Metadata section appears when metadata_text is provided."""
    prompt = metric._get_prompt_template(
        input="Q",
        output="A",
        expected_output="A",
        context=[],
        metadata_text='{"confidence": 0.9}',
    )
    assert "Response Metadata:" in prompt
    assert '"confidence": 0.9' in prompt


def test_prompt_template_metadata_and_tool_calls_independent(metric):
    """Metadata and Tool Calls sections render independently in the prompt."""
    prompt_tc_only = metric._get_prompt_template(
        input="Q",
        output="A",
        expected_output="A",
        context=[],
        tool_calls_text='[{"name": "fn"}]',
    )
    prompt_meta_only = metric._get_prompt_template(
        input="Q",
        output="A",
        expected_output="A",
        context=[],
        metadata_text='{"k": "v"}',
    )
    prompt_both = metric._get_prompt_template(
        input="Q",
        output="A",
        expected_output="A",
        context=[],
        metadata_text='{"k": "v"}',
        tool_calls_text='[{"name": "fn"}]',
    )

    assert "Tool Calls:" in prompt_tc_only
    assert "Response Metadata:" not in prompt_tc_only

    assert "Response Metadata:" in prompt_meta_only
    assert "Tool Calls:" not in prompt_meta_only

    assert "Response Metadata:" in prompt_both
    assert "Tool Calls:" in prompt_both


def test_evaluate_passes_tool_calls_to_template(metric):
    """tool_calls are serialized and included in the rendered prompt."""
    metric.min_score = 0.0
    metric.max_score = 10.0
    metric.threshold = 5.0

    with patch.object(metric.model, "a_generate", new_callable=AsyncMock) as mock_a_generate:
        mock_a_generate.return_value = {"score": 8.0, "reason": "ok"}

        result = metric.evaluate(
            input="Q",
            output="A",
            expectations="A",
            context=[],
            tool_calls=[{"name": "get_weather", "arguments": {"city": "Berlin"}}],
        )

        assert result.score == 8.0
        call_args = mock_a_generate.call_args
        prompt = call_args[0][0]
        assert "Tool Calls:" in prompt
        assert "get_weather" in prompt


@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(
    "score,min_score,max_score",
    [
        (-1.0, 0.0, 1.0),
        (2.0, 0.0, 1.0),
        (float("nan"), 0.0, 1.0),
        (float("inf"), 0.0, 1.0),
        (float("-inf"), 0.0, 1.0),
        (11.0, 1.0, 10.0),
    ],
)
def test_evaluate_invalid_model_score_returns_error(
    metric: NumericJudge, score: float, min_score: float, max_score: float, use_async: bool
) -> None:
    metric.min_score = min_score
    metric.max_score = max_score
    metric.threshold = (min_score + max_score) / 2

    with patch.object(metric.model, "a_generate", new_callable=AsyncMock) as generate:
        generate.return_value = {"score": score, "reason": "Model response"}
        inputs = {"input": "Question", "output": "Answer", "expectations": None}
        result = (
            asyncio.run(metric.a_evaluate(**inputs)) if use_async else metric.evaluate(**inputs)
        )

    assert result.score == 0.0
    assert result.details["is_successful"] is False
    assert result.details["exception_type"] == "ValueError"
    assert "finite and between" in result.details["error"]
    assert result.details["min_score"] == min_score
    assert result.details["max_score"] == max_score


@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(
    "score,min_score,max_score,is_successful",
    [
        (0.0, 0.0, 1.0, False),
        (0.5, 0.0, 1.0, True),
        (1.0, 0.0, 1.0, True),
        (1.0, 1.0, 10.0, False),
        (5.5, 1.0, 10.0, True),
        (10.0, 1.0, 10.0, True),
        (-10.0, -10.0, -1.0, False),
        (-5.5, -10.0, -1.0, True),
        (-1.0, -10.0, -1.0, True),
    ],
)
def test_evaluate_valid_model_score_preserves_configured_scale(
    metric: NumericJudge,
    score: float,
    min_score: float,
    max_score: float,
    is_successful: bool,
    use_async: bool,
) -> None:
    metric.min_score = min_score
    metric.max_score = max_score
    metric.threshold = (min_score + max_score) / 2

    with patch.object(metric.model, "a_generate", new_callable=AsyncMock) as generate:
        generate.return_value = {"score": score, "reason": "Valid model response"}
        inputs = {"input": "Question", "output": "Answer", "expectations": None}
        result = (
            asyncio.run(metric.a_evaluate(**inputs)) if use_async else metric.evaluate(**inputs)
        )

    assert result.score == score
    assert result.details["score"] == score
    assert result.details["is_successful"] is is_successful
    assert "error" not in result.details
