"""Naming and pricing the model a cost estimate uses, without building it."""

import uuid
from types import SimpleNamespace

import litellm
import pytest

from rhesis.backend.app.quota import hosted_pricing
from rhesis.backend.app.utils import usage_tracking, user_model_utils


def _user(model_id=None):
    evaluation = SimpleNamespace(model_id=model_id)
    return SimpleNamespace(
        organization_id=uuid.uuid4(),
        settings=SimpleNamespace(models=SimpleNamespace(evaluation=evaluation)),
    )


def _row(provider, name, key="sk-own"):
    return SimpleNamespace(
        provider_type=SimpleNamespace(type_value=provider), model_name=name, key=key
    )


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

    def test_a_rhesis_hosted_model_is_named_as_the_default_it_runs_on(self, monkeypatch):
        """It had no price in the estimate; the spend cap charges it as the default."""
        monkeypatch.setattr(
            user_model_utils, "_load_model_row", lambda *_a: _row("rhesis", "default", key=None)
        )
        monkeypatch.setattr(user_model_utils, "_default_model", lambda _p: "openai/gpt-4o-mini")

        name = user_model_utils.model_name_for(None, _user(uuid.uuid4()), "evaluation")

        assert name == "openai/gpt-4o-mini"
        assert hosted_pricing.listed_cost_usd(name, 1000, 300) is not None

    def test_a_rhesis_model_with_its_own_key_keeps_its_name(self, monkeypatch):
        monkeypatch.setattr(
            user_model_utils, "_load_model_row", lambda *_a: _row("rhesis", "default")
        )

        name = user_model_utils.model_name_for(None, _user(uuid.uuid4()), "evaluation")

        assert name == "rhesis/default"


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


@pytest.mark.unit
class TestShownModelName:
    """What users see: the platform's own model is named only when they run the platform."""

    @pytest.fixture(autouse=True)
    def _default(self, monkeypatch):
        monkeypatch.setattr(user_model_utils, "_default_model", lambda _p: "vertex_ai/gemini")

    def _deployment(self, monkeypatch, is_local):
        settings = SimpleNamespace(is_local=is_local)
        monkeypatch.setattr(usage_tracking, "get_application_settings", lambda: settings)

    @pytest.mark.parametrize("model_id", [None, uuid.uuid4()])
    @pytest.mark.parametrize("is_local, shown", [(False, "Rhesis"), (True, "vertex_ai/gemini")])
    def test_the_platform_s_model(self, monkeypatch, model_id, is_local, shown):
        self._deployment(monkeypatch, is_local)
        hosted = _row("rhesis", "default", key=None)
        monkeypatch.setattr(user_model_utils, "_load_model_row", lambda *_a: hosted)

        assert user_model_utils.shown_model_name(None, _user(model_id), "evaluation") == shown

    def test_the_organization_s_own_model_keeps_its_name(self, monkeypatch):
        self._deployment(monkeypatch, False)
        own = _row("openai", "gpt-4o")
        monkeypatch.setattr(user_model_utils, "_load_model_row", lambda *_a: own)

        name = user_model_utils.shown_model_name(None, _user(uuid.uuid4()), "evaluation")

        assert name == "openai/gpt-4o"
