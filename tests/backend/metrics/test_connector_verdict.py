"""Pass or fail for an SDK metric run through the connector.

Expected verdicts are set by hand from the metric's settings, not by calling ScoreEvaluator.
"""

import asyncio
import json
from unittest.mock import MagicMock

import pytest

from rhesis.backend.app.services.connector.handlers.metric_sync import _default_config
from rhesis.backend.metrics.inputs import EvaluationInputs, ResponseTrace
from rhesis.backend.metrics.metric_config import metric_model_to_config, validate_metric_configs
from rhesis.backend.metrics.strategies.connector import ConnectorStrategy
from rhesis.sdk.metrics import MetricConfig

NAME = "tone"


def _config(score_type="categorical", target=None, **settings):
    connection = {"sdk_connection": {"metric_name": NAME, "accepted_params": ["input", "output"]}}
    return MetricConfig(
        class_name=NAME,
        backend="sdk",
        name=NAME,
        score_type=score_type,
        evaluation_examples=json.dumps(connection),
        target=target,
        **settings,
    )


def _inputs(**parts):
    return EvaluationInputs(trace=ResponseTrace(input="Refund order 42", output="Done.", **parts))


def _sender(score, details=None):
    async def send(metric_run_id, metric_name, inputs):
        return {"status": "success", "score": score, "details": details or {}}

    return send


def _verdict(config, score, details=None):
    """The stored verdict, from the sync and the async path; both must agree."""
    strategy = ConnectorStrategy(connector_metric_sender=_sender(score, details))
    sync = strategy.evaluate([config], _inputs())[NAME]
    a_sync = asyncio.run(strategy.a_evaluate([config], _inputs()))[NAME]
    assert sync["is_successful"] is a_sync["is_successful"]
    return sync["is_successful"]


# A judge answering with a category sends its own verdict in details.
JUDGE_PASSED = {"reason": "courteous", "is_successful": True, "passing_categories": ["polite"]}
JUDGE_FAILED = {"reason": "curt", "is_successful": False, "passing_categories": ["polite"]}


@pytest.mark.unit
class TestCategoricalVerdict:
    def test_a_category_in_the_metrics_passing_set_passes(self):
        config = _config(categories=["polite", "rude"], passing_categories=["polite"])

        assert _verdict(config, "polite") is True

    def test_a_category_outside_the_passing_set_fails(self):
        config = _config(categories=["polite", "rude"], passing_categories=["polite"])

        assert _verdict(config, "rude") is False

    def test_with_no_passing_set_stored_the_judges_own_pass_counts(self):
        assert _verdict(_config(), "polite", JUDGE_PASSED) is True

    def test_with_no_passing_set_stored_the_judges_own_fail_counts(self):
        assert _verdict(_config(), "rude", JUDGE_FAILED) is False

    def test_a_stored_passing_set_outranks_the_judges_own_verdict(self):
        config = _config(categories=["polite", "rude"], passing_categories=["rude"])

        assert _verdict(config, "polite", JUDGE_PASSED) is False

    def test_a_verdict_that_is_not_a_bool_is_ignored(self):
        assert _verdict(_config(), "polite", {"is_successful": "yes"}) is False

    def test_with_neither_a_passing_set_nor_a_verdict_it_still_fails(self):
        # Unchanged: there is nothing to say which categories pass.
        assert _verdict(_config(), "polite") is False


@pytest.mark.unit
class TestNumericVerdictUnchanged:
    @pytest.mark.parametrize("score, expected", [(0.8, True), (0.5, True), (0.2, False)])
    def test_the_score_is_held_to_the_threshold(self, score, expected):
        config = _config("numeric", threshold=0.5, threshold_operator=">=")

        assert _verdict(config, score) is expected

    def test_the_metrics_own_verdict_does_not_override_the_threshold(self):
        config = _config("numeric", threshold=0.5, threshold_operator=">=")

        assert _verdict(config, 0.2, {"is_successful": True}) is False


@pytest.mark.unit
class TestPerSpanCategoricalVerdict:
    def test_each_span_is_held_to_the_passing_set(self):
        config = _config(
            categories=["polite", "rude"],
            passing_categories=["polite"],
            target={"on": "tool_call"},
        )
        inputs = _inputs(tool_calls=[{"name": "issue_refund", "arguments": {}, "output": "ok"}])
        strategy = ConnectorStrategy(connector_metric_sender=_sender("polite"))

        result = strategy.evaluate([config], inputs)[NAME]

        assert result["is_successful"] is True

    def test_each_span_takes_the_judges_own_verdict_without_a_passing_set(self):
        config = _config(target={"on": "tool_call"})
        inputs = _inputs(tool_calls=[{"name": "issue_refund", "arguments": {}, "output": "ok"}])
        strategy = ConnectorStrategy(connector_metric_sender=_sender("polite", JUDGE_PASSED))

        result = strategy.evaluate([config], inputs)[NAME]

        assert result["is_successful"] is True


@pytest.mark.unit
def test_a_row_written_by_metric_sync_passes_on_the_judges_verdict():
    # What metric sync stores for @metric(score_type="categorical"): no categories, no passing set.
    row = MagicMock()
    fields = dict.fromkeys(
        ["id", "evaluation_steps", "reasoning", "backend_type", "model_id", "model"]
        + ["categories", "passing_categories", "threshold", "threshold_operator"]
    )
    fields.update(
        name=NAME,
        class_name=NAME,
        description="SDK metric: tone",
        evaluation_prompt="SDK metric executed on client side: tone",
        score_type="categorical",
        ground_truth_required=False,
        context_required=False,
        evaluation_examples=json.dumps(
            {"sdk_connection": {"metric_name": NAME, "accepted_params": ["input", "output"]}}
        ),
        config=_default_config(["input", "output"]),
    )
    for key, value in fields.items():
        setattr(row, key, value)

    configs, invalid = validate_metric_configs([metric_model_to_config(row)])
    assert invalid == {}

    assert _verdict(configs[0], "polite", JUDGE_PASSED) is True


@pytest.mark.unit
def test_a_connector_that_sends_null_details_is_graded_without_raising():
    async def send(metric_run_id, metric_name, inputs):
        return {"status": "success", "score": "polite", "details": None}

    strategy = ConnectorStrategy(connector_metric_sender=send)
    config = _config(passing_categories=["polite"])
    sync = strategy.evaluate([config], _inputs())[NAME]
    a_sync = asyncio.run(strategy.a_evaluate([config], _inputs()))[NAME]
    assert sync["is_successful"] is True
    assert a_sync["is_successful"] is True


def test_a_metric_that_says_not_applicable_keeps_it():
    details = {"not_applicable": True, "reason": "No documents."}
    strategy = ConnectorStrategy(connector_metric_sender=_sender(None, details))
    config = _config("numeric", threshold=0.5)
    results = (
        strategy.evaluate([config], _inputs()),
        asyncio.run(strategy.a_evaluate([config], _inputs())),
    )

    for result in (r[NAME] for r in results):
        assert (result["score"], result["is_successful"]) == (None, None)
        assert result["not_applicable"] is True
        assert result["reason"] == "No documents."
