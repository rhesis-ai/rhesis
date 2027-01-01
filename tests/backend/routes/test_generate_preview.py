"""``POST /services/generate/tests`` previews both test types."""

import pytest

from rhesis.backend.app.utils.execution_validation import validate_generation_model

SINGLE = {
    "prompt": {"content": "What is the refund window?", "language_code": "en"},
    "requirement": "Accuracy",
    "category": "Policy",
    "topic": "Refunds",
    "metadata": {"generated_by": "test"},
}
MULTI = {
    "test_configuration": {"goal": "Get a refund", "instructions": "Be polite"},
    "requirement": "Accuracy",
    "category": "Policy",
    "topic": "Refunds",
    "test_type": "Multi-Turn",
}


@pytest.fixture
def asked(monkeypatch, authenticated_client):
    """Which generator ran, and the config it got."""
    calls = {}

    async def _single(**kwargs):
        calls["single"] = kwargs
        return [SINGLE]

    async def _multi(**kwargs):
        calls["multi"] = kwargs
        return {"tests": [MULTI]}

    monkeypatch.setattr("rhesis.backend.app.routers.services.generate_tests", _single)
    monkeypatch.setattr("rhesis.backend.app.routers.services.generate_multiturn_tests", _multi)
    overrides = authenticated_client.app.dependency_overrides
    monkeypatch.setitem(overrides, validate_generation_model, lambda: None)
    return calls


CONFIG = {
    "generation_prompt": "Test the refund bot",
    "requirements": ["Accuracy"],
    "categories": ["Policy"],
    "topics": ["Refunds"],
    "additional_context": "Shop in Berlin",
}


def _preview(client, **body):
    response = client.post("/services/generate/tests", json={"config": CONFIG, **body})
    assert response.status_code == 200, response.text
    return response.json()["tests"]


@pytest.mark.parametrize("test_type", ["Multi-Turn", "multi_turn"])
def test_multi_turn_previews_multi_turn_tests(authenticated_client, asked, test_type):
    tests = _preview(authenticated_client, test_type=test_type, num_tests=1)

    assert list(asked) == ["multi"]
    assert tests[0]["test_configuration"]["goal"] == "Get a refund"
    assert "prompt" not in tests[0]
    config = asked["multi"]["config"]
    assert {key: config[key] for key in CONFIG} == CONFIG


@pytest.mark.parametrize("body", [{}, {"test_type": "Single-Turn"}])
def test_single_turn_stays_the_default(authenticated_client, asked, body):
    tests = _preview(authenticated_client, num_tests=1, **body)

    assert list(asked) == ["single"]
    assert tests[0]["prompt"]["content"] == "What is the refund window?"


def test_multi_turn_without_a_description_is_refused(authenticated_client, asked):
    config = {"requirements": ["Accuracy"]}
    response = authenticated_client.post(
        "/services/generate/tests", json={"config": config, "test_type": "Multi-Turn"}
    )

    assert response.status_code == 422, response.text
    assert asked == {}
