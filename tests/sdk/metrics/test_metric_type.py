"""Every metric class says how it scores, and a judge pushes it."""

import pytest

from rhesis.sdk.metrics import (
    CodeMetric,
    GoalAchievementJudge,
    Judge,
    Metric,
    ToolCallTrajectory,
    TrajectoryJudge,
)
from rhesis.sdk.metrics.base import MetricType, ScoreType
from rhesis.sdk.metrics.providers.deepeval.factory import DeepEvalMetricFactory
from rhesis.sdk.metrics.providers.garak.detector_metric import GarakDetectorMetric
from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory
from rhesis.sdk.metrics.utils import metric_push_body

NATIVE = {
    "Judge": MetricType.JUDGE,
    "GoalAchievementJudge": MetricType.JUDGE,
    "TrajectoryJudge": MetricType.JUDGE,
    "FieldRule": MetricType.RULE,
    "ResponseRule": MetricType.RULE,
    "ToolCallTrajectory": MetricType.RULE,
    "CodeMetric": MetricType.CODE,
}


def test_every_native_class_has_its_type():
    factory = RhesisMetricFactory()
    names = factory.list_supported_metrics()
    assert {name: factory.metric_class(name).METRIC_TYPE for name in names} == NATIVE


def test_framework_classes_are_framework_metrics():
    classes = [*DeepEvalMetricFactory._metrics.values(), GarakDetectorMetric]
    assert {cls.METRIC_TYPE for cls in classes} == {MetricType.FRAMEWORK}


@pytest.mark.parametrize(
    "make",
    [
        lambda: Metric(name="m", evaluation_prompt="p", min_score=0, max_score=1, threshold=1),
        lambda: Metric(
            name="m", evaluation_prompt="p", categories=["a", "b"], passing_categories="a"
        ),
        lambda: Judge("p"),
        GoalAchievementJudge,
        TrajectoryJudge,
    ],
)
def test_a_judge_is_pushed_as_one(make):
    assert metric_push_body(make().config, False)["metric_type"] == "judge"


def test_an_instance_has_the_type_of_its_class():
    code = CodeMetric(name="c", code="def evaluate(output):\n    return True")
    assert code.metric_type == MetricType.CODE
    assert ToolCallTrajectory().metric_type == MetricType.RULE


class TestHowAJudgeAnswers:
    def test_the_score_type_decides_over_left_over_settings(self):
        """A stored metric can hold categories from before it gave a score, and the reverse."""
        settings = {"categories": ["a", "b"], "passing_categories": ["a"], "threshold": 0.3}
        by_score = Judge("p", score_type="numeric", **settings)
        by_category = Judge("p", score_type="categorical", **settings)

        assert by_score.score_type == ScoreType.NUMERIC
        assert (by_score.threshold, by_score.config.categories) == (0.3, None)
        assert by_category.score_type == ScoreType.CATEGORICAL
        assert (by_category.categories, by_category.config.threshold) == (["a", "b"], None)

    def test_a_judge_without_criteria_is_refused(self):
        with pytest.raises(TypeError, match="evaluation_prompt"):
            Judge(name="n")
