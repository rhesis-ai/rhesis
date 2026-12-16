"""POST /test_sets/bulk says how many tests the set actually got.

The MCP ``count_check`` on ``create_test_set_bulk`` reads ``total_tests`` out
of this response to contradict an agent reporting the number it sent rather
than the number written (issue #2516). The field was absent for as long as
the check existed, so the check was a no-op on the one tool the issue was
about. These tests pin the field to the real size of the set.
"""

from fastapi import status
from fastapi.testclient import TestClient


def _payload(name: str, prompts: list[str]) -> dict:
    return {
        "name": name,
        "test_set_type": "Single-Turn",
        "tests": [
            {
                "prompt": {"content": content},
                "requirement": "Answers the question",
                "category": "Functional",
                "topic": "General",
            }
            for content in prompts
        ],
    }


class TestBulkCreateTestSetReportsItsSize:
    """The response has to carry the written count, not the requested one."""

    def test_the_response_counts_the_tests_created(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/test_sets/bulk", json=_payload("Counted set", ["one", "two", "three"])
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["total_tests"] == 3

    def test_the_two_counts_in_the_response_agree(self, authenticated_client: TestClient):
        """``attributes.metadata.total_tests`` has always been there, nested
        too deep for count_check to read. The top-level field is the same
        number, and has to stay the same number."""
        response = authenticated_client.post(
            "/test_sets/bulk", json=_payload("Agreeing set", ["one", "two", "three"])
        )

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert body["total_tests"] == body["attributes"]["metadata"]["total_tests"]

    def test_appending_reports_the_batch_not_the_new_total(self, authenticated_client: TestClient):
        """POST /tests/bulk is how a set larger than one call gets built, and
        the Architect sums the total_tests of each batch to know how big the
        set became. That sum is only right while this field means "written by
        this call". If it ever became "size of the set now", every batched set
        would be counted several times over and read as an overshoot.
        """
        created = authenticated_client.post(
            "/test_sets/bulk", json=_payload("Appended set", ["one", "two"])
        )
        assert created.status_code == status.HTTP_200_OK
        test_set_id = created.json()["id"]

        appended = authenticated_client.post(
            "/tests/bulk",
            json={
                "test_set_id": test_set_id,
                "tests": [
                    {
                        "prompt": {"content": content},
                        "requirement": "Answers the question",
                        "category": "Functional",
                        "topic": "General",
                    }
                    for content in ("three", "four", "five")
                ],
            },
        )

        assert appended.status_code == status.HTTP_200_OK
        assert appended.json()["total_tests"] == 3

        listed = authenticated_client.get(f"/test_sets/{test_set_id}/tests")
        assert len(listed.json()) == 5

    def test_the_count_matches_what_the_set_holds(self, authenticated_client: TestClient):
        """Reading the tests back must agree with the number the write claimed.

        A count taken from the request would still read 2 here; only one taken
        from the set itself stays right when those two numbers diverge.
        """
        created = authenticated_client.post(
            "/test_sets/bulk", json=_payload("Readback set", ["alpha", "beta"])
        )
        assert created.status_code == status.HTTP_200_OK
        claimed = created.json()["total_tests"]

        listed = authenticated_client.get(f"/test_sets/{created.json()['id']}/tests")
        assert listed.status_code == status.HTTP_200_OK
        assert claimed == len(listed.json())


class TestBulkCreateKeepsTheExpectedResponse:
    def test_a_test_level_expected_response_goes_on_the_prompt(
        self, authenticated_client: TestClient
    ):
        """Dropped, the judge has no right answer and passes every test."""
        payload = _payload("Expected set", ["How long is the free trial?"])
        payload["tests"][0]["expected_response"] = "21 days"

        created = authenticated_client.post("/test_sets/bulk", json=payload)

        assert created.status_code == status.HTTP_200_OK, created.text
        tests = authenticated_client.get(f"/test_sets/{created.json()['id']}/tests").json()
        assert tests[0]["prompt"]["expected_response"] == "21 days"

    def test_without_a_prompt_it_is_refused(self, authenticated_client: TestClient):
        payload = _payload("Multi set", ["unused"])
        test = payload["tests"][0]
        del test["prompt"]
        test["test_configuration"] = {"goal": "Ask about the trial"}
        test["expected_response"] = "21 days"

        response = authenticated_client.post("/test_sets/bulk", json=payload)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "prompt.expected_response" in response.text


class TestBulkCreateTakesTestsAsAgentsWriteThem:
    def test_a_plain_string_prompt_is_its_content(self, authenticated_client: TestClient):
        payload = _payload("String set", ["unused"])
        payload["tests"][0]["prompt"] = "How long is the free trial?"
        payload["tests"][0]["expected_response"] = "21 days"

        created = authenticated_client.post("/test_sets/bulk", json=payload)

        assert created.status_code == status.HTTP_200_OK, created.text
        prompt = authenticated_client.get(f"/test_sets/{created.json()['id']}/tests").json()[0][
            "prompt"
        ]
        assert prompt["content"] == "How long is the free trial?"
        assert prompt["expected_response"] == "21 days"

    def test_appending_takes_the_same_forms(self, authenticated_client: TestClient):
        created = authenticated_client.post("/test_sets/bulk", json=_payload("Append set", ["a"]))
        test_set_id = created.json()["id"]
        test = {**_payload("x", ["b"])["tests"][0], "prompt": "Do tokens expire?"}
        test["expected_response"] = "After 365 days"

        appended = authenticated_client.post(
            "/tests/bulk", json={"test_set_id": test_set_id, "tests": [test]}
        )

        assert appended.status_code == status.HTTP_200_OK, appended.text
        prompts = [
            t["prompt"] for t in authenticated_client.get(f"/test_sets/{test_set_id}/tests").json()
        ]
        added = next(p for p in prompts if p["content"] == "Do tokens expire?")
        assert added["expected_response"] == "After 365 days"


class TestBulkCreateReusesRequirements:
    def test_a_name_in_other_case_reuses_the_requirement(self, authenticated_client: TestClient):
        """Tests naming "correct api limits" belong to "Correct API Limits", or they get a
        new requirement with no metrics and are never judged."""
        made = authenticated_client.post("/requirements/", json={"name": "Correct API Limits"})
        assert made.status_code == status.HTTP_200_OK, made.text
        payload = _payload("Case set", ["one"])
        payload["tests"][0]["requirement"] = "correct api limits"

        created = authenticated_client.post("/test_sets/bulk", json=payload)

        assert created.status_code == status.HTTP_200_OK, created.text
        tests = authenticated_client.get(f"/test_sets/{created.json()['id']}/tests").json()
        assert tests[0]["requirement_id"] == made.json()["id"]
