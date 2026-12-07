"""A ``rhesis`` provider model is priced as the cloud model behind it, in the estimate
and in the recorded run usage."""

from types import SimpleNamespace

import pytest

from rhesis.backend.app.config.settings import get_rhesis_settings
from rhesis.backend.app.quota import hosted_pricing
from rhesis.backend.app.services.dev_run import estimate
from rhesis.backend.app.services.dev_run.run_usage import price_usage


def _cloud_cost(input_tokens, output_tokens):
    return hosted_pricing.listed_cost_usd(
        get_rhesis_settings().cloud_model, input_tokens, output_tokens
    )


@pytest.mark.unit
class TestPricedAs:
    @pytest.mark.parametrize("name", ["rhesis/rhesis", "rhesisllm/rhesis", "rhesis/default"])
    def test_rhesis_provider_spellings_map_to_the_cloud_model(self, name):
        assert hosted_pricing.priced_as(name) == get_rhesis_settings().cloud_model

    def test_the_cloud_model_comes_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("RHESIS_CLOUD_MODEL", "openai/gpt-4o-mini")
        get_rhesis_settings.cache_clear()
        try:
            assert hosted_pricing.priced_as("rhesis/rhesis") == "openai/gpt-4o-mini"
        finally:
            monkeypatch.undo()
            get_rhesis_settings.cache_clear()

    @pytest.mark.parametrize("name", ["openai/gpt-4o", "rhesis", "unknown/model"])
    def test_other_names_are_left_alone(self, name):
        assert hosted_pricing.priced_as(name) == name

    def test_the_cloud_model_has_a_listed_price(self):
        assert _cloud_cost(1000, 300) > 0


@pytest.mark.unit
class TestEstimate:
    def test_a_rhesis_model_is_priced_at_the_cloud_model_not_the_fallback(self, monkeypatch):
        monkeypatch.setattr(estimate, "model_name_for", lambda *_a: "rhesis/rhesis")
        monkeypatch.setattr(hosted_pricing, "_fallback_rate", lambda: 1.0)
        multi_turn = SimpleNamespace(test_configuration={"goal": "g", "max_turns": 2})
        shape = estimate.RunShape(tests=[multi_turn], repeats=1, metrics=1, concurrency=1)

        cost = estimate.rhesis_cost(None, None, shape)

        per_high = 2 * _cloud_cost(*estimate.PENELOPE_TOKENS) + _cloud_cost(*estimate.JUDGE_TOKENS)
        assert cost.high == pytest.approx(round(per_high * estimate.HIGH, 4))


@pytest.mark.unit
class TestPriceUsage:
    def test_a_rhesis_model_is_priced_and_not_listed_as_unpriced(self):
        usage = price_usage({"rhesisllm/rhesis": {"input_tokens": 1000, "output_tokens": 300}})

        assert usage["models"]["rhesisllm/rhesis"]["cost_usd"] == round(_cloud_cost(1000, 300), 6)
        assert usage["cost_usd"] > 0
        assert "unpriced_models" not in usage

    def test_an_unknown_model_is_still_listed_as_unpriced(self):
        usage = price_usage({"nosuch/model-x": {"input_tokens": 10, "output_tokens": 5}})

        assert usage["unpriced_models"] == ["nosuch/model-x"]
        assert usage["cost_usd"] == 0
