"""Both bulk routes store every field a test carries, and /tests/bulk says what it created.

Endpoint request templates read `test_parameters`, so a test created without them runs with
blank values. Before this, /test_sets/bulk dropped `test_parameters` and /tests/bulk dropped
the test's metadata, both silently, and /tests/bulk returned no ids to find the tests by.
"""

from fastapi import status
from fastapi.testclient import TestClient

PARAMETERS = {"account": "A-17", "region": "eu"}
METADATA = {"source": "import", "case": 3}


def _test(content: str) -> dict:
    return {
        "prompt": {"content": content},
        "requirement": "Answers the question",
        "category": "Functional",
        "topic": "General",
        "test_parameters": PARAMETERS,
        "metadata": METADATA,
    }


class TestTestSetBulkKeepsFields:
    def test_parameters_and_metadata_are_stored(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/test_sets/bulk",
            json={"name": "Kept fields", "tests": [_test("q1")]},
        )
        assert response.status_code == status.HTTP_200_OK

        tests = authenticated_client.get(f"/test_sets/{response.json()['id']}/tests").json()
        assert [t["test_parameters"] for t in tests] == [PARAMETERS]
        assert [t["test_metadata"] for t in tests] == [METADATA]


class TestTestsBulkKeepsFields:
    def test_it_returns_the_ids_it_created(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/tests/bulk", json={"tests": [_test("a"), _test("b")]}
        )
        assert response.status_code == status.HTTP_200_OK
        body = response.json()

        assert body["total_tests"] == 2
        assert len(body["test_ids"]) == 2
        contents = {
            authenticated_client.get(f"/tests/{test_id}").json()["prompt"]["content"]
            for test_id in body["test_ids"]
        }
        assert contents == {"a", "b"}

    def test_parameters_and_metadata_are_stored(self, authenticated_client: TestClient):
        response = authenticated_client.post("/tests/bulk", json={"tests": [_test("kept")]})
        assert response.status_code == status.HTTP_200_OK

        stored = authenticated_client.get(f"/tests/{response.json()['test_ids'][0]}").json()
        assert stored["test_parameters"] == PARAMETERS
        assert stored["test_metadata"] == METADATA

    def test_category_folds_into_topic_and_origin_and_language_are_stored(
        self, authenticated_client: TestClient
    ):
        test = _test("labelled")
        test["origin"] = "import"
        test["prompt"]["language_code"] = "de"
        response = authenticated_client.post("/tests/bulk", json={"tests": [test]})
        assert response.status_code == status.HTTP_200_OK

        stored = authenticated_client.get(f"/tests/{response.json()['test_ids'][0]}").json()
        assert stored["topic"]["name"] == "Functional › General"
        assert stored["origin"] == "import"
        assert stored["language_code"] == "de"


class TestCategoryOnReads:
    """SDK 0.23.1 won't push a test without a category, so reads give the path's first level."""

    def test_a_read_gives_the_first_level_and_pushing_it_back_keeps_the_path(
        self, authenticated_client: TestClient
    ):
        created = authenticated_client.post("/tests/bulk", json={"tests": [_test("pulled")]})
        test_id = created.json()["test_ids"][0]

        read = authenticated_client.get(f"/tests/{test_id}").json()
        assert read["category"] == "Functional"

        # What 0.23.1 sends after a pull: the category and the topic's stored name.
        response = authenticated_client.put(
            f"/tests/{test_id}",
            json={
                "category": read["category"],
                "topic": read["topic"]["name"],
                "requirement": read["requirement"]["name"],
                "prompt": {"content": "pulled, then edited"},
                "test_type": "Single-Turn",
            },
        )
        assert response.status_code == status.HTTP_200_OK

        stored = authenticated_client.get(f"/tests/{test_id}").json()
        assert stored["topic"]["levels"] == ["Functional", "General"]
        assert stored["category"] == "Functional"

    def test_a_test_without_a_topic_has_no_category(self, authenticated_client: TestClient):
        test = _test("bare")
        del test["category"], test["topic"]
        created = authenticated_client.post("/tests/bulk", json={"tests": [test]})

        read = authenticated_client.get(f"/tests/{created.json()['test_ids'][0]}").json()
        assert read["topic"] is None
        assert read["category"] is None


class TestOldClientCategoryUpdate:
    def test_changing_only_the_category_swaps_the_paths_first_level(
        self, authenticated_client: TestClient
    ):
        created = authenticated_client.post("/tests/bulk", json={"tests": [_test("moved")]})
        test_id = created.json()["test_ids"][0]

        response = authenticated_client.put(f"/tests/{test_id}", json={"category": "Safety"})
        assert response.status_code == status.HTTP_200_OK

        stored = authenticated_client.get(f"/tests/{test_id}").json()
        assert stored["topic"]["name"] == "Safety › General"

    def test_a_category_named_like_the_second_level_keeps_both(
        self, authenticated_client: TestClient
    ):
        created = authenticated_client.post("/tests/bulk", json={"tests": [_test("same")]})
        test_id = created.json()["test_ids"][0]

        response = authenticated_client.put(f"/tests/{test_id}", json={"category": "General"})
        assert response.status_code == status.HTTP_200_OK

        stored = authenticated_client.get(f"/tests/{test_id}").json()
        assert stored["topic"]["levels"] == ["General", "General"]
