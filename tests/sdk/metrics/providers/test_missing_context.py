"""Metrics that need retrieved context, on a trace without any."""

import asyncio

import pytest

from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import CategoricalJudge, Expectations, NumericJudge
from rhesis.sdk.metrics.providers.deepeval.metrics import (
    DeepEvalContextualPrecision,
    DeepEvalContextualRecall,
    DeepEvalContextualRelevancy,
    DeepEvalFaithfulness,
)
from rhesis.sdk.metrics.providers.native.rules import NO_CONTEXT, NO_EXPECTED_RESPONSE
from rhesis.sdk.models.base import BaseLLM


class NeverAsked(BaseLLM):
    def __init__(self):
        super().__init__("never-asked")

    def load_model(self):
        return self

    def generate(self, *args, **kwargs):
        raise AssertionError("There is nothing to ask the model about")

    a_generate = generate
    generate_batch = generate


def _categorical(**settings):
    return CategoricalJudge(categories=["yes", "no"], passing_categories=["no"], **settings)


def _evaluate(metric, awaited, **given):
    return asyncio.run(metric.a_evaluate(**given)) if awaited else metric.evaluate(**given)


@pytest.mark.parametrize("awaited", [False, True])
@pytest.mark.parametrize("judge", [NumericJudge, _categorical])
@pytest.mark.parametrize("reads", ["input_output", "trace"])
def test_a_judge_that_needs_context_is_not_applicable_without_it(judge, reads, awaited):
    metric = judge(
        name="leaks",
        evaluation_prompt="Judge it",
        requires_context=True,
        judge_input=reads,
        model=NeverAsked(),
    )
    result = _evaluate(metric, awaited, input="Hi", output="Hello")
    assert (result.score, result.details["is_successful"]) == (None, None)
    assert result.details["not_applicable"] is True
    assert result.details["reason"] == NO_CONTEXT


@pytest.mark.parametrize("awaited", [False, True])
@pytest.mark.parametrize(
    "metric, given",
    [
        (DeepEvalFaithfulness, {"input": "Hi", "output": "Hello"}),
        (DeepEvalContextualRelevancy, {"input": "Hi"}),
        (DeepEvalContextualPrecision, {"input": "Hi", "output": "Hello"}),
        (DeepEvalContextualRecall, {"input": "Hi", "output": "Hello"}),
    ],
)
def test_a_deepeval_metric_that_needs_context_is_not_applicable_without_it(metric, given, awaited):
    result = _evaluate(metric(model=NeverAsked()), awaited, **given)
    assert (result.score, result.details["not_applicable"]) == (None, True)
    assert result.details["reason"] == NO_CONTEXT


@pytest.mark.parametrize("expected", [None, " "])
@pytest.mark.parametrize("metric", [DeepEvalContextualPrecision, DeepEvalContextualRecall])
def test_a_deepeval_metric_that_needs_an_expected_response_says_so(metric, expected):
    result = metric(model=NeverAsked()).evaluate(
        trace=Trace.from_response("Hi", "Hello", context=["A document"]),
        expectations=Expectations(response=expected),
    )
    assert (result.score, result.details["not_applicable"]) == (None, True)
    assert result.details["reason"] == NO_EXPECTED_RESPONSE
