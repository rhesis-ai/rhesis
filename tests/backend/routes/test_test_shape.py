"""Every route that writes a test stores its turns, simulation, expectations and metrics,
validates them with ``TestSpec``, and refuses the old fields, naming what replaced each."""

import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app import models

SCRIPTED = {
    "turns": [
        {"input": "Hi", "expect": {"response": "Hello"}},
        {"input": "What can you do?"},
    ],
}
SIMULATED = {
    "turns": [{"input": "I want a refund"}],
    "simulation": {"instructions": "Be impatient", "max_turns": 4},
    "expect": {"goal": "The refund is processed", "restrictions": "Never share card numbers"},
}


LABELS = {"requirement": "Answers", "topic": "Functional › General"}


def _bulk(*tests: dict) -> list:
    return [{**LABELS, **test} for test in tests]


def _create(client: TestClient, body: dict) -> dict:
    response = client.post("/tests/", json=body)
    assert response.status_code == status.HTTP_200_OK, response.text
    return client.get(f"/tests/{response.json()['id']}").json()


class TestCreateWithTurns:
    def test_scripted_test_round_trips(self, authenticated_client: TestClient):
        test = _create(authenticated_client, SCRIPTED)

        assert [turn["input"] for turn in test["turns"]] == ["Hi", "What can you do?"]
        assert test["turns"][0]["expect"]["response"] == "Hello"
        assert test["simulation"] is None
        for old in ("prompt", "prompt_id", "test_type", "test_configuration", "category"):
            assert old not in test

    def test_simulated_test_round_trips(self, authenticated_client: TestClient):
        test = _create(authenticated_client, SIMULATED)

        assert test["simulation"]["instructions"] == "Be impatient"
        assert test["simulation"]["max_turns"] == 4
        assert test["expect"]["goal"] == "The refund is processed"
        assert test["expect"]["restrictions"] == "Never share card numbers"

    def test_test_metrics_are_stored(self, authenticated_client: TestClient):
        metric = {"name": "Mentions the order id", "class_name": "NumericJudge"}
        test = _create(authenticated_client, {**SCRIPTED, "metrics": [metric]})

        assert [m["name"] for m in test["metrics"]] == ["Mentions the order id"]

    @pytest.mark.parametrize(
        "body, field",
        [
            ({"simulation": {"max_turns": 3}}, "goal"),
            ({"turns": [{"input": "a", "reply": "b", "expect": {"response": "c"}}]}, "turns"),
            ({"turns": [{"input": "a"}], "expect": {"response": "b"}}, "expect"),
        ],
    )
    def test_shape_breaking_a_rule_is_422(self, authenticated_client: TestClient, body, field):
        response = authenticated_client.post("/tests/", json=body)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert field in response.text

    def test_empty_test_is_422(self, authenticated_client: TestClient):
        response = authenticated_client.post("/tests/", json={"topic": "Functional"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_metric_named_like_a_project_metric_is_422(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        test_db.add(
            models.Metric(
                name="Answer Relevance",
                evaluation_prompt="Is the answer relevant?",
                score_type="numeric",
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )
        )
        test_db.commit()

        response = authenticated_client.post(
            "/tests/",
            json={
                **SCRIPTED,
                "metrics": [{"name": "answer relevance", "class_name": "NumericJudge"}],
            },
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "project metric" in response.text


class TestOldFieldsAreRefused:
    def test_an_old_field_is_422_naming_its_replacement(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/tests/", json={**SCRIPTED, "prompt": {"content": "Hi"}}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "prompt was replaced by turns" in response.text

    @pytest.mark.parametrize(
        "field, value",
        [("priority", 1), ("status_id", str(uuid.uuid4()))],
        ids=["priority", "status"],
    )
    def test_priority_and_status_point_at_tags(
        self, authenticated_client: TestClient, field, value
    ):
        response = authenticated_client.post("/tests/", json={**SCRIPTED, field: value})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert f"{field} was replaced by tags" in response.text

    def test_a_set_type_is_422(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/test_sets/bulk",
            json={"name": "Typed", "test_set_type": "Multi-Turn", "tests": _bulk(SCRIPTED)},
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "test_set_type was replaced by" in response.text


class TestUpdate:
    def test_new_turns_replace_the_old(self, authenticated_client: TestClient):
        test = _create(authenticated_client, SCRIPTED)

        response = authenticated_client.put(
            f"/tests/{test['id']}", json={"turns": [{"input": "Only this"}]}
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        stored = authenticated_client.get(f"/tests/{test['id']}").json()
        assert [turn["input"] for turn in stored["turns"]] == ["Only this"]

    def test_update_without_shape_keeps_it(self, authenticated_client: TestClient):
        test = _create(authenticated_client, SIMULATED)

        response = authenticated_client.put(f"/tests/{test['id']}", json={"language_code": "de"})
        assert response.status_code == status.HTTP_200_OK, response.text

        stored = authenticated_client.get(f"/tests/{test['id']}").json()
        assert stored["simulation"] == test["simulation"]
        assert stored["expect"] == test["expect"]

    def test_update_that_breaks_a_rule_is_422(self, authenticated_client: TestClient):
        test = _create(authenticated_client, SIMULATED)

        response = authenticated_client.put(f"/tests/{test['id']}", json={"expect": {}})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_a_simulated_test_without_a_goal_can_be_given_one(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        # Carried over from before the rules: it simulates but has no goal.
        test = models.Test(
            organization_id=test_org_id, user_id=authenticated_user_id, simulate=True, max_turns=3
        )
        test_db.add(test)
        test_db.commit()

        response = authenticated_client.put(f"/tests/{test.id}", json={"expect": {"goal": "Book"}})
        assert response.status_code == status.HTTP_200_OK, response.text

        stored = authenticated_client.get(f"/tests/{test.id}").json()
        assert stored["simulation"]["max_turns"] == 3
        assert stored["expect"]["goal"] == "Book"


class TestBulk:
    def test_tests_bulk_takes_the_new_shape(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/tests/bulk", json={"tests": _bulk(SCRIPTED, SIMULATED)}
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        stored = [
            authenticated_client.get(f"/tests/{test_id}").json()
            for test_id in response.json()["test_ids"]
        ]
        assert sorted(test["simulation"] is not None for test in stored) == [False, True]

    def test_tests_bulk_names_the_broken_test(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/tests/bulk", json={"tests": _bulk(SCRIPTED, {"simulation": {}})}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "test[1]" in response.text

    def test_a_set_can_mix_scripted_and_simulated_tests(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/test_sets/bulk", json={"name": "Mixed", "tests": _bulk(SCRIPTED, SIMULATED)}
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        tests = authenticated_client.get(f"/test_sets/{response.json()['id']}/tests").json()
        assert sorted(test["simulation"] is not None for test in tests) == [False, True]


class TestProjectMetricNames:
    def test_project_metric_cannot_take_a_test_metric_name(self, authenticated_client: TestClient):
        _create(
            authenticated_client,
            {**SCRIPTED, "metrics": [{"name": "Mentions the order", "class_name": "NumericJudge"}]},
        )

        response = authenticated_client.post(
            "/metrics/",
            json={
                "name": "mentions the order",
                "evaluation_prompt": "Does it?",
                "score_type": "numeric",
                "min_score": 0,
                "max_score": 1,
                "threshold": 0.5,
            },
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "own metric" in response.text


class TestSimulatingSets:
    def test_only_sets_with_a_simulated_test_are_listed(
        self, authenticated_client: TestClient, test_db
    ):
        from rhesis.backend.app.crud.test_set import simulating_test_set_ids

        ids = {}
        for name, tests in (("scripted", [SCRIPTED]), ("mixed", [SCRIPTED, SIMULATED])):
            response = authenticated_client.post(
                "/test_sets/bulk", json={"name": name, "tests": _bulk(*tests)}
            )
            assert response.status_code == status.HTTP_200_OK, response.text
            ids[name] = uuid.UUID(response.json()["id"])

        assert simulating_test_set_ids(test_db, list(ids.values())) == {ids["mixed"]}


class TestListByContent:
    """The tests grid searches and sorts on ``content``: a test's first input, else its goal."""

    def test_filter_and_sort_on_content(self, authenticated_client: TestClient):
        for body in (
            {"turns": [{"input": "banana bread recipe"}]},
            {"turns": [{"input": "apple pie recipe"}]},
            {"turns": [], "simulation": {}, "expect": {"goal": "cherry recipe booked"}},
            {"turns": [{"input": "Unrelated"}]},
        ):
            _create(authenticated_client, body)

        response = authenticated_client.get(
            "/tests/",
            params={
                "$filter": "contains(tolower(content), 'recipe')",
                "sort_by": "content",
                "sort_order": "asc",
            },
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        contents = [
            test["turns"][0]["input"] if test["turns"] else test["expect"]["goal"]
            for test in response.json()
        ]
        assert contents == [
            "apple pie recipe",
            "banana bread recipe",
            "cherry recipe booked",
        ]
