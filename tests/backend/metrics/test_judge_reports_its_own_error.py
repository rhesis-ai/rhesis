"""A judge that catches its model's failure is stored as errored, not as a fail."""

import asyncio
from concurrent.futures import Future

import pytest

from rhesis.backend.app.outcomes import Execution, classify_metrics
from rhesis.backend.app.services.metric_results import effective_verdict, entry_error
from rhesis.backend.metrics.inputs import EvaluationInputs, ResponseTrace
from rhesis.backend.metrics.strategies.local import LocalStrategy, evaluation_deadline
from rhesis.sdk.metrics import CategoricalJudge, MetricConfig, MetricResult, NumericJudge
from rhesis.sdk.models.base import BaseLLM

OUTAGE = "503 model overloaded"


class Model(BaseLLM):
    """Answers with ``reply``, or raises it."""

    def __init__(self, reply):
        self.reply = reply
        self.model_name = "fake"

    def load_model(self):
        return self

    def generate(self, *args, **kwargs):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    async def a_generate(self, *args, **kwargs):
        return self.generate()

    def generate_batch(self, *args, **kwargs):
        return [self.generate()]


def numeric(reply):
    judge = NumericJudge(
        name="Helpful",
        evaluation_prompt="Is it helpful?",
        min_score=0,
        max_score=1,
        threshold=0.5,
        model=Model(reply),
    )
    return judge, MetricConfig(
        class_name="NumericJudge", backend="rhesis", name="Helpful", threshold=0.5
    )


def categorical(reply):
    judge = CategoricalJudge(
        name="Tone",
        evaluation_prompt="Which tone?",
        categories=["polite", "rude"],
        passing_categories=["polite"],
        model=Model(reply),
    )
    return judge, MetricConfig(
        class_name="CategoricalJudge",
        backend="rhesis",
        name="Tone",
        categories=["polite", "rude"],
        passing_categories=["polite"],
    )


def evaluate(judge, config, is_async, target=None):
    """The stored entry, through the strategy's threaded or async path."""
    strategy = LocalStrategy()
    config.target = target
    inputs = EvaluationInputs(trace=ResponseTrace(input="hi", output="hello"))
    task = ("Metric", config.class_name, judge, config, "rhesis")
    if is_async:
        _, entry = asyncio.run(
            strategy._a_eval_one_with_retry(*task, inputs, evaluation_deadline(60))
        )
        return entry
    [entry] = strategy._execute_metrics_in_parallel(
        [(config.class_name, judge, config, "rhesis")], inputs, 1, evaluation_deadline(60)
    ).values()
    return entry


@pytest.mark.unit
@pytest.mark.parametrize("is_async", [False, True])
class TestJudgeErrors:
    @pytest.mark.parametrize("target", [None, {"on": "turn"}])
    @pytest.mark.parametrize("build", [numeric, categorical])
    def test_a_model_outage_is_an_error(self, build, target, is_async):
        entry = evaluate(*build(RuntimeError(OUTAGE)), is_async, target)

        assert OUTAGE in entry_error(entry)
        assert OUTAGE in entry["reason"]
        assert entry["error_type"] == "RuntimeError"
        assert effective_verdict(entry) is None
        assert classify_metrics({"Metric": entry})[0] is Execution.ERROR

    def test_a_reply_the_judge_cannot_use_is_an_error(self, is_async):
        assert entry_error(evaluate(*numeric({"score": 7, "reason": "great"}), is_async))

    @pytest.mark.parametrize("score, passed", [(0.0, False), (0.9, True)])
    def test_a_real_verdict_stays(self, is_async, score, passed):
        entry = evaluate(*numeric({"score": score, "reason": "judged"}), is_async)

        assert (entry_error(entry), entry["is_successful"], entry["score"]) == (None, passed, score)


@pytest.mark.unit
def test_an_inconclusive_result_with_an_error_stays_inconclusive():
    """A Garak detector that can't run here says why, and has no verdict by design."""
    result = MetricResult(
        score=None,
        details={"is_successful": None, "inconclusive": True, "error": "no such detector"},
    )
    config = MetricConfig(class_name="GarakDetectorMetric", backend="garak", name="Detector")

    future = Future()
    future.set_result(result)

    entry = LocalStrategy()._process_metric_result(future, "GarakDetectorMetric", config, "garak")

    assert entry_error(entry) is None
    assert entry["is_successful"] is None
