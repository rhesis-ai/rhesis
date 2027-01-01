"""A result keeps the question and expected answer it ran with, also after the test is edited."""

import uuid

import pytest

from rhesis.backend.app import models


@pytest.fixture
def edited_after_run(
    authenticated_client, test_db, test_org_id, authenticated_user_id, db_endpoint
):
    """A result, whose test got another question and expected answer afterwards."""
    labels = {"requirement": "Accuracy", "topic": "Refunds", "category": "Policy"}
    old = {"content": f"Old question {uuid.uuid4().hex[:8]}", "expected_response": "30 days"}
    test = authenticated_client.post("/tests/", json={"prompt": old, **labels}).json()
    owner = {"organization_id": test_org_id, "user_id": authenticated_user_id}
    configuration = models.TestConfiguration(endpoint_id=db_endpoint.id, **owner)
    test_db.add(configuration)
    test_db.flush()
    result = models.TestResult(
        test_configuration_id=configuration.id,
        test_id=uuid.UUID(test["id"]),
        prompt_id=uuid.UUID(test["prompt_id"]),
        test_output={"output": "30 days"},
        execution="ok",
        verdict="pass",
        **owner,
    )
    test_db.add(result)
    test_db.flush()
    result_id = str(result.id)
    new = {"content": "New question", "expected_response": "14 days"}
    edited = authenticated_client.put(f"/tests/{test['id']}", json={"prompt": new})
    assert edited.status_code == 200, edited.text
    return result_id, old


def _asked(result):
    prompt = result.get("prompt") or {}
    return {key: prompt.get(key) for key in ("content", "expected_response")}


def test_one_result_has_the_prompt_it_ran(authenticated_client, edited_after_run):
    result_id, old = edited_after_run
    result = authenticated_client.get(f"/test_results/{result_id}").json()
    assert _asked(result) == old
    assert result["test"]["prompt"]["content"] == "New question"


@pytest.mark.parametrize("extra", ["", "&strip_conversation=true"])
def test_listed_results_have_the_prompt_they_ran(authenticated_client, edited_after_run, extra):
    result_id, old = edited_after_run
    url = f"/test_results/?$filter=id eq {result_id}{extra}"
    (result,) = authenticated_client.get(url).json()
    assert _asked(result) == old
