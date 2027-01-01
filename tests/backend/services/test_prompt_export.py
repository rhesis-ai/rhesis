"""The CSV of a test set has a row for every test."""

from fastapi.testclient import TestClient


def test_tests_with_the_same_question_each_get_a_row(authenticated_client: TestClient):
    tests = [
        {
            "prompt": {"content": "What is the refund window?", "language_code": "en"},
            "requirement": "Accuracy",
            "category": "Policy",
            "topic": topic,
        }
        for topic in ("Refunds", "Returns")
    ]
    created = authenticated_client.post(
        "/test_sets/bulk",
        json={"name": "Shared question", "test_set_type": "Single-Turn", "tests": tests},
    )
    assert created.status_code == 200, created.text

    csv = authenticated_client.get(f"/test_sets/{created.json()['id']}/download").text

    assert csv.count("What is the refund window?") == 2
    assert "Refunds" in csv and "Returns" in csv
