"""Tests for TestExecutor.execute_metric."""

import json
from unittest.mock import AsyncMock, patch

import pytest

from rhesis.sdk.connector.executor import TestExecutor
from rhesis.sdk.connector.schemas import MetricResultMessage
from rhesis.sdk.metrics import CategoricalJudge, NumericJudge


@pytest.fixture
def executor():
    """Create a test executor."""
    return TestExecutor()


@pytest.fixture
def sync_metric():
    """Sync metric function (input, output only)."""

    def score_metric(input: str, output: str) -> dict:
        length_ratio = len(output) / max(len(input), 1)
        return {"score": min(length_ratio, 1.0)}

    return score_metric


@pytest.fixture
def async_metric():
    """Async metric function comparing the output with the expected response."""

    async def score_metric(output: str, expectations) -> dict:
        match = 1.0 if output == expectations.response else 0.0
        return {"score": match, "details": {"reason": "exact match"}}

    return score_metric


@pytest.fixture
def failing_metric():
    """Metric function that raises."""

    def bad_metric(input: str, output: str) -> dict:
        raise ValueError("metric computation failed")

    return bad_metric


@pytest.mark.asyncio
async def test_execute_sync_metric(executor, sync_metric):
    """Test executing a synchronous metric."""
    result = await executor.execute_metric(
        metric_func=sync_metric,
        metric_name="length_ratio",
        inputs={
            "input": "hello",
            "output": "hello world",
        },
        accepted_params=["input", "output"],
    )

    assert result["status"] == "success"
    assert result["score"] is not None
    assert result["error"] is None
    assert result["duration_ms"] > 0


@pytest.mark.asyncio
async def test_execute_async_metric(executor, async_metric):
    """Test executing an async metric."""
    result = await executor.execute_metric(
        metric_func=async_metric,
        metric_name="exact_match",
        inputs={
            "input": "what is 2+2?",
            "output": "4",
            "expectations": {"response": "4"},
        },
        accepted_params=["output", "expectations"],
    )

    assert result["status"] == "success"
    assert result["score"] == 1.0
    assert result["details"]["reason"] == "exact match"


@pytest.mark.asyncio
async def test_execute_metric_filters_inputs(executor):
    """Test that only accepted_params are passed to the metric function."""
    received_kwargs = {}

    def capture_metric(input: str, output: str) -> dict:
        received_kwargs.update({"input": input, "output": output})
        return {"score": 1.0}

    await executor.execute_metric(
        metric_func=capture_metric,
        metric_name="capture",
        inputs={
            "input": "hello",
            "output": "world",
            "expectations": {"response": "should be filtered"},
        },
        accepted_params=["input", "output"],
    )

    assert received_kwargs == {"input": "hello", "output": "world"}


@pytest.mark.asyncio
async def test_execute_metric_receives_the_trace_as_a_trace(executor):
    """The trace arrives as JSON and reaches the metric as a Trace it can query."""
    from rhesis.sdk.entities.trace import Trace

    received = {}

    def count_tool_calls(input: str, output: str, trace: Trace) -> dict:
        received["trace"] = trace
        return {"score": float(len(trace.spans(kind="tool.invoke")))}

    payload = {
        "trace_id": "a" * 32,
        "project_id": "p",
        "root_spans": [
            {
                "span_id": "b" * 16,
                "span_name": "function.endpoint_rest_invoke",
                "children": [
                    {"span_id": "c" * 16, "span_name": "ai.tool.invoke", "span_type": "tool.invoke"}
                ],
            }
        ],
    }
    result = await executor.execute_metric(
        metric_func=count_tool_calls,
        metric_name="tool_calls",
        inputs={"input": "hi", "output": "done", "trace": payload},
        accepted_params=["input", "output", "trace"],
    )

    assert isinstance(received["trace"], Trace)
    assert result["score"] == 1.0


@pytest.mark.asyncio
async def test_execute_metric_receives_expectations_as_expectations(executor):
    """Expectations arrive as JSON and reach the metric as Expectations."""
    from rhesis.sdk.metrics.expectations import Expectations

    received = {}

    def capture(expectations) -> dict:
        received["expectations"] = expectations
        return {"score": 1.0}

    await executor.execute_metric(
        metric_func=capture,
        metric_name="capture",
        inputs={"expectations": {"response": "4", "goal": "Add"}},
        accepted_params=["expectations"],
    )

    assert received["expectations"] == Expectations(response="4", goal="Add")


@pytest.mark.asyncio
async def test_execute_metric_receives_no_expectations_as_none(executor):
    """Production traces have no expectations."""
    received = {}

    def capture(expectations) -> dict:
        received["expectations"] = expectations
        return {"score": 1.0}

    await executor.execute_metric(
        metric_func=capture,
        metric_name="capture",
        inputs={"expectations": None},
        accepted_params=["expectations"],
    )

    assert received["expectations"] is None


@pytest.mark.asyncio
async def test_execute_metric_failure(executor, failing_metric):
    """Test metric that raises an exception."""
    result = await executor.execute_metric(
        metric_func=failing_metric,
        metric_name="bad_metric",
        inputs={
            "input": "hello",
            "output": "world",
        },
        accepted_params=["input", "output"],
    )

    assert result["status"] == "error"
    assert result["score"] is None
    assert "metric computation failed" in result["error"]
    assert result["duration_ms"] > 0


@pytest.mark.asyncio
async def test_execute_metric_bare_score_return(executor):
    """Test metric that returns a bare numeric value."""

    def bare_metric(input: str, output: str) -> float:
        return 0.75

    result = await executor.execute_metric(
        metric_func=bare_metric,
        metric_name="bare",
        inputs={"input": "a", "output": "b"},
        accepted_params=["input", "output"],
    )

    assert result["status"] == "success"
    assert result["score"] == 0.75
    assert result["details"] == {}


@pytest.mark.asyncio
async def test_execute_metric_object_result(executor):
    """Test metric that returns an object with .score and .details."""

    class MetricResult:
        def __init__(self, score, details):
            self.score = score
            self.details = details

    def obj_metric(input: str, output: str):
        return MetricResult(0.95, {"reason": "very good"})

    result = await executor.execute_metric(
        metric_func=obj_metric,
        metric_name="obj_metric",
        inputs={"input": "a", "output": "b"},
        accepted_params=["input", "output"],
    )

    assert result["status"] == "success"
    assert result["score"] == 0.95
    assert result["details"]["reason"] == "very good"


def _numeric_judge():
    # Scores run from 0 to 1 and pass at 0.5 or above.
    return NumericJudge(name="helpfulness", evaluation_prompt="Is the answer helpful?")


def _categorical_judge():
    return CategoricalJudge(
        name="tone",
        evaluation_prompt="What is the tone?",
        categories=["polite", "rude"],
        passing_categories=["polite"],
        requires_ground_truth=False,
    )


async def _run_judge(executor, judge, reply):
    """Run a judge through the connector with its model replying ``reply``."""

    async def judge_metric(input: str, output: str):
        return await judge.a_evaluate(input=input, output=output)

    with patch.object(judge.model, "a_generate", new_callable=AsyncMock) as a_generate:
        a_generate.return_value = reply
        result = await executor.execute_metric(
            metric_func=judge_metric,
            metric_name=judge.name,
            inputs={"input": "Where is my order?", "output": "It ships today."},
            accepted_params=["input", "output"],
        )
    # Whatever comes back must be sendable to the backend.
    json.dumps(MetricResultMessage(metric_run_id="run", **result).model_dump())
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "judge, reply, error_text",
    [
        # No score in the reply.
        (_numeric_judge, {"reason": "looks fine"}, "Field required"),
        # A score outside 0 to 1.
        (_numeric_judge, {"score": 7, "reason": "great"}, "between 0 and 1, got 7.0"),
        # A category the metric doesn't have.
        (_categorical_judge, {"score": "neutral", "reason": "flat"}, "polite"),
    ],
    ids=["numeric-no-score", "numeric-out-of-range", "categorical-unknown-category"],
)
async def test_a_judge_reply_that_cannot_be_read_is_an_error(executor, judge, reply, error_text):
    result = await _run_judge(executor, judge(), reply)

    assert result["status"] == "error"
    assert result["score"] is None
    assert result["details"] == {}
    assert error_text in result["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "judge, reply, score, passed",
    [
        (_numeric_judge, {"score": 0.2, "reason": "vague"}, 0.2, False),
        (_numeric_judge, {"score": 0.5, "reason": "fine"}, 0.5, True),
        (_categorical_judge, {"score": "rude", "reason": "curt"}, "rude", False),
    ],
    ids=["numeric-fail", "numeric-pass-at-threshold", "categorical-fail"],
)
async def test_a_judge_verdict_is_still_a_success(executor, judge, reply, score, passed):
    result = await _run_judge(executor, judge(), reply)

    assert result["status"] == "success"
    assert result["score"] == score
    assert result["details"]["is_successful"] is passed
    assert "error" not in result["details"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "details, status",
    [
        ({"error": "rate limited"}, "error"),
        ({"error": None, "reason": "ok"}, "success"),
        ({"error": "", "reason": "ok"}, "success"),
    ],
)
async def test_a_plain_metric_reporting_an_error_is_an_error(executor, details, status):
    def plain_metric(output: str) -> dict:
        return {"score": 0.0, "details": details}

    result = await executor.execute_metric(
        metric_func=plain_metric,
        metric_name="plain",
        inputs={"input": "a", "output": "b"},
        accepted_params=["output"],
    )

    assert result["status"] == status
    if status == "error":
        assert result["error"] == "rate limited"
        assert result["score"] is None
    else:
        assert result["score"] == 0.0
