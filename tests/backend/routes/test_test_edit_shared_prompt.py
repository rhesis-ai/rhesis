"""Tests with the same question and expected answer share one prompt row."""

import uuid

import pytest


@pytest.fixture
def twins(authenticated_client):
    """Two tests asking the same question, as the app creates them."""
    question = f"What is the refund window? {uuid.uuid4().hex[:8]}"
    body = {
        "prompt": {"content": question, "expected_response": "30 days"},
        "requirement": "Accuracy",
        "topic": "Refunds",
        "category": "Policy",
    }
    made = [authenticated_client.post("/tests/", json=body) for _ in range(2)]
    assert [r.status_code for r in made] == [200, 200], made[0].text
    first, second = (r.json() for r in made)
    assert first["prompt_id"] == second["prompt_id"]
    return first, second, question


def _prompt(client, test_id):
    prompt = client.get(f"/tests/{test_id}").json()["prompt"]
    return prompt["content"], prompt["expected_response"]


def test_editing_one_test_leaves_the_other_alone(authenticated_client, twins):
    first, second, question = twins

    edit = {"prompt": {"content": question, "expected_response": "14 days"}}
    response = authenticated_client.put(f"/tests/{first['id']}", json=edit)

    assert response.status_code == 200, response.text
    assert _prompt(authenticated_client, first["id"]) == (question, "14 days")
    assert _prompt(authenticated_client, second["id"]) == (question, "30 days")
