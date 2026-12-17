"""Whether the instance can run Penelope and the judges, and the fix when it cannot."""

from types import SimpleNamespace

import pytest

from rhesis.backend.app.services import instance_readiness as readiness

pytestmark = pytest.mark.unit

USER = SimpleNamespace(organization_id="org", id="user")


@pytest.fixture
def instance(monkeypatch):
    """Settings and model state the test sets; a ready local instance by default."""
    state = SimpleNamespace(
        quotas=False,
        rhesis_key=True,
        problem=None,
        model="openai/gpt-4o",
        signals={"present": False, "key_valid": None},
    )
    monkeypatch.setattr(
        readiness,
        "get_application_settings",
        lambda: SimpleNamespace(
            usage_quotas_enabled=state.quotas, enable_rhesis_key=state.rhesis_key
        ),
    )
    monkeypatch.setattr(
        readiness,
        "get_frontend_settings",
        lambda: SimpleNamespace(url="http://localhost:3000/"),
    )
    monkeypatch.setattr(readiness, "model_setup_problem", lambda db, user, purpose: state.problem)
    monkeypatch.setattr(readiness, "model_name_for", lambda db, user, purpose: state.model)
    monkeypatch.setattr(readiness, "get_availability_signals", lambda db, org: state.signals)
    return state


def test_kind_follows_usage_quotas(instance):
    assert readiness.instance_readiness(None, USER)["kind"] == "local"
    instance.quotas = True
    assert readiness.instance_readiness(None, USER)["kind"] == "cloud"


def test_own_provider_is_ready(instance):
    assert readiness.instance_readiness(None, USER) == {"kind": "local", "model_ready": True}


def test_a_model_that_does_not_build_is_not_ready(instance):
    instance.problem = object()

    result = readiness.instance_readiness(None, USER)

    assert result["model_ready"] is False
    assert [p["code"] for p in result["problems"]] == ["no_model"]


@pytest.mark.parametrize("purpose", ["generation", "execution", "evaluation"])
def test_each_model_role_must_build(instance, monkeypatch, purpose):
    """Penelope runs on the execution model and the judges on the evaluation model."""
    monkeypatch.setattr(
        readiness,
        "model_setup_problem",
        lambda db, user, asked: object() if asked == purpose else None,
    )

    assert readiness.model_ready(None, USER) is False


@pytest.mark.parametrize("provider", ["rhesis", "polyphemus"])
def test_a_rhesis_model_needs_the_platform_key(instance, provider):
    instance.model = f"{provider}/default"

    assert readiness.model_ready(None, USER) is False
    instance.signals = {"present": True, "key_valid": None}
    assert readiness.model_ready(None, USER) is True
    instance.signals = {"present": True, "key_valid": False}
    assert readiness.model_ready(None, USER) is False


def test_without_the_platform_key_feature_the_key_is_not_asked_for(instance):
    instance.model = "rhesis/default"
    instance.rhesis_key = False

    assert readiness.model_ready(None, USER) is True


def test_the_problem_names_both_fixes(instance):
    problem = readiness.no_model_problem()

    assert problem["code"] == "no_model"
    assert "http://localhost:3000/models?link=cloud" in problem["fix"]
    assert "rhesis link-cloud" in problem["fix"]
    assert "own provider on the Models page" in problem["fix"]
