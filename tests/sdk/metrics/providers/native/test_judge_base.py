import pytest

from rhesis.sdk.metrics.base import MetricType, ScoreType
from rhesis.sdk.metrics.providers.native.base import JudgeBase
from rhesis.sdk.metrics.providers.native.configs import BaseJudgeConfig
from rhesis.sdk.models.providers.gemini import GeminiLLM


@pytest.fixture
def config():
    config = BaseJudgeConfig(
        name="test_metric",
        description="test_description",
        score_type="numeric",
        metric_type="judge",
        requires_context=True,
        requires_ground_truth=True,
    )
    return config


@pytest.fixture
def metric(config):
    return JudgeBase(config, model="gemini")


def test_prompt_metric_base__init__(metric):
    assert metric.name == "test_metric"
    assert metric.description == "test_description"
    assert metric.score_type == ScoreType.NUMERIC
    assert metric.metric_type == MetricType.JUDGE
    assert isinstance(metric.model, GeminiLLM)


def test_validate_evaluate_inputs(metric):
    # Valid call with all required inputs (metric has requires_context=True)
    metric._validate_evaluate_inputs("input", "output", "expected_output", ["context"])

    assert hasattr(metric, "requires_ground_truth")
    assert hasattr(metric, "requires_context")

    # Invalid input type
    with pytest.raises(ValueError):
        metric._validate_evaluate_inputs(1, "output", "expected_output", ["context"])

    # Invalid output type
    with pytest.raises(ValueError):
        metric._validate_evaluate_inputs("input", 1, "expected_output", ["context"])


def test_nothing_to_judge_without_what_the_metric_requires(metric):
    assert metric._nothing_to_judge("expected", ["context"]) is None
    for expected, context, missing in (
        (None, ["context"], "expected response"),
        (" ", ["context"], "expected response"),
        ("expected", None, "retrieved context"),
        ("expected", ["", "  "], "retrieved context"),
    ):
        result = metric._nothing_to_judge(expected, context)
        assert result.details["not_applicable"] is True
        assert missing in result.details["reason"]


def test_get_base_details(metric):
    metric.score_type = ScoreType.NUMERIC
    assert metric._get_base_details("test_prompt") == {
        "score_type": ScoreType.NUMERIC.value,
        "prompt": "test_prompt",
        "name": "test_metric",
    }


class TestGetAnnotations:
    """A metric reaches the judgements people left about it."""

    def test_resolves_by_id_when_the_metric_has_one(self, metric, monkeypatch):
        metric.id = "11111111-1111-1111-1111-111111111111"
        asked = {}

        def fake_for_metric(identifier):
            asked["identifier"] = identifier
            return ["annotation"]

        monkeypatch.setattr(
            "rhesis.sdk.entities.annotation.Annotations.for_metric", fake_for_metric
        )

        assert metric.get_annotations() == ["annotation"]
        # The id, not the name: tuning judgements are filed under it, and a
        # renamed metric keeps them.
        assert asked["identifier"] == metric.id

    def test_falls_back_to_the_name_before_a_push(self, metric, monkeypatch):
        metric.id = None
        asked = {}
        monkeypatch.setattr(
            "rhesis.sdk.entities.annotation.Annotations.for_metric",
            lambda identifier: asked.setdefault("identifier", identifier) or [],
        )

        metric.get_annotations()

        assert asked["identifier"] == "test_metric"

    def test_says_what_is_missing_with_neither(self, metric):
        metric.id = None
        metric.name = None

        with pytest.raises(ValueError, match="must have an id or a name"):
            metric.get_annotations()
