from unittest.mock import patch

from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.strategies.local import (
    LocalStrategy,
    evaluation_deadline,
)

LOCAL_MODULE = "rhesis.backend.metrics.strategies.local"


def test_default_evaluation_timeout():
    with patch(f"{LOCAL_MODULE}.get_job_limit_settings") as settings:
        settings.return_value.evaluation_timeout = 600

        assert LocalStrategy().evaluation_timeout == 600


def test_explicit_evaluation_timeout():
    strategy = LocalStrategy(evaluation_timeout=1200)

    assert strategy.evaluation_timeout == 1200


def test_deadline_uses_default_timeout():
    with (
        patch(f"{LOCAL_MODULE}.time.monotonic", return_value=1000.0),
        patch(f"{LOCAL_MODULE}.get_job_limit_settings") as settings,
    ):
        settings.return_value.evaluation_timeout = 600

        assert evaluation_deadline() == 1600.0


def test_deadline_uses_project_timeout():
    with patch(f"{LOCAL_MODULE}.time.monotonic", return_value=1000.0):
        assert evaluation_deadline(1200) == 2200.0


def test_evaluator_propagates_timeout():
    evaluator = MetricEvaluator(evaluation_timeout=1200)

    assert evaluator._local_strategy.evaluation_timeout == 1200


def test_evaluators_have_independent_timeouts():
    first = MetricEvaluator(evaluation_timeout=900)
    second = MetricEvaluator(evaluation_timeout=1800)

    assert first._local_strategy.evaluation_timeout == 900
    assert second._local_strategy.evaluation_timeout == 1800
