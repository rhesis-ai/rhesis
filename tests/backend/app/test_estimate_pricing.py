"""Naming and pricing the model a cost estimate uses, without building it."""

import uuid
from types import SimpleNamespace

import litellm
import pytest

from rhesis.backend.app.quota import hosted_pricing
from rhesis.backend.app.utils import user_model_utils


def _user(model_id=None):
    evaluation = SimpleNamespace(model_id=model_id)
    return SimpleNamespace(
        organization_id=uuid.uuid4(),
        settings=SimpleNamespace(models=SimpleNamespace(evaluation=evaluation)),
    )


def _row(provider, name):
    return SimpleNamespace(provider_type=SimpleNamespace(type_value=provider), model_name=name)


@pytest.mark.unit
class TestModelNameFor:
    def test_the_deployment_default_without_a_setting(self, monkeypatch):
        monkeypatch.setattr(user_model_utils, "_default_model", lambda _p: "vertex_ai/gemini")

        assert user_model_utils.model_name_for(None, _user(), "evaluation") == "vertex_ai/gemini"

    def test_the_user_s_setting_by_provider_and_name(self, monkeypatch):
        monkeypatch.setattr(
            user_model_utils, "_load_model_row", lambda *_a: _row("openai", "gpt-4o")
        )

        name = user_model_utils.model_name_for(None, _user(uuid.uuid4()), "evaluation")

        assert name == "openai/gpt-4o"

    def test_an_override_wins_and_a_missing_row_falls_back(self, monkeypatch):
        seen = []

        def load(_db, model_id, _org):
            seen.append(model_id)

        monkeypatch.setattr(user_model_utils, "_load_model_row", load)
        monkeypatch.setattr(user_model_utils, "_default_model", lambda _p: "rhesis/rhesis")
        override = str(uuid.uuid4())

        name = user_model_utils.model_name_for(None, _user(uuid.uuid4()), "evaluation", override)

        assert (name, seen) == ("rhesis/rhesis", [override])


@pytest.mark.unit
class TestListedCost:
    def test_a_listed_model_is_priced_as_litellm_prices_it(self):
        prompt, completion = litellm.cost_per_token(
            model="openai/gpt-4o-mini", prompt_tokens=1000, completion_tokens=300
        )

        assert hosted_pricing.listed_cost_usd("openai/gpt-4o-mini", 1000, 300) == pytest.approx(
            prompt + completion
        )

    def test_an_unlisted_model_has_no_price(self):
        assert hosted_pricing.listed_cost_usd("rhesis/rhesis", 1000, 300) is None
