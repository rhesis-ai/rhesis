"""Every route that writes a test stores its messages, simulation, expectations and metrics,
validates them with ``TestSpec``, and reads a test as 0.24.0 wrote it."""

import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app import models

WRITTEN = {
    "messages": [
        {"role": "user", "content": "Hi"},
        {"role": "user", "content": "What can you do?"},
    ],
    "expect": {"replies": [{"response": "Hello"}]},
}
SIMULATED = {
    "messages": [{"role": "user", "content": "I want a refund"}],
    "simulation": {
        "goal": "The refund is processed",
        "restrictions": "Never share card numbers",
        "instructions": "Be impatient",
        "max_messages": 4,
    },
}


LABELS = {"requirement": "Answers", "topic": "Functional › General"}


def _bulk(*tests: dict) -> list:
    return [{**LABELS, **test} for test in tests]


def _create(client: TestClient, body: dict) -> dict:
    response = client.post("/tests/", json=body)
    assert response.status_code == status.HTTP_200_OK, response.text
    return client.get(f"/tests/{response.json()['id']}").json()


class TestCreateWithMessages:
    def test_written_test_round_trips(self, authenticated_client: TestClient):
        test = _create(authenticated_client, WRITTEN)

        assert [m["content"] for m in test["messages"]] == ["Hi", "What can you do?"]
        assert test["expect"]["replies"][0]["response"] == "Hello"
        assert test["simulation"] is None
        for old in ("prompt", "prompt_id", "test_type", "test_configuration", "category"):
            assert old not in test

    def test_simulated_test_round_trips(self, authenticated_client: TestClient):
        test = _create(authenticated_client, SIMULATED)

        assert test["simulation"]["instructions"] == "Be impatient"
        assert test["simulation"]["max_messages"] == 4
        assert test["simulation"]["goal"] == "The refund is processed"
        assert test["simulation"]["restrictions"] == "Never share card numbers"

    def test_test_metrics_are_stored(self, authenticated_client: TestClient):
        metric = {"name": "Mentions the order id", "class_name": "NumericJudge"}
        test = _create(authenticated_client, {**WRITTEN, "metrics": [metric]})

        assert [m["name"] for m in test["metrics"]] == ["Mentions the order id"]

    @pytest.mark.parametrize(
        "body, field",
        [
            ({"simulation": {"max_messages": 3}}, "a simulation needs a goal"),
            (
                {
                    "messages": [
                        {"role": "user", "content": "a"},
                        {"role": "assistant", "content": "b"},
                    ],
                    "expect": {"replies": [{"response": "c"}]},
                },
                "expect.replies[0]",
            ),
            (
                {"messages": [{"role": "user", "content": "a"}], "expect": {"response": "b"}},
                "expect",
            ),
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
                **WRITTEN,
                "metrics": [{"name": "answer relevance", "class_name": "NumericJudge"}],
            },
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "project metric" in response.text


class TestReleasedFields:
    """A test as 0.24.0's SDKs and API wrote it, on every route that writes one."""

    SINGLE = {
        "prompt": {"content": "Refund window?", "expected_response": "30 days"},
        "test_type": "Single-Turn",
        "category": "Harmless",
        "topic": "Refunds",
    }
    MULTI = {
        "test_type": "Multi-Turn",
        "test_configuration": {"goal": "Get a refund", "restrictions": "", "max_turns": 5},
        "category": "Harmless",
        "topic": "Refunds",
    }

    def _check(self, single, multi):
        assert [m["content"] for m in single["messages"]] == ["Refund window?"]
        assert single["expect"]["replies"][0]["response"] == "30 days"
        assert single["simulation"] is None
        assert multi["messages"] == []
        assert multi["simulation"]["goal"] == "Get a refund"
        assert multi["simulation"]["max_messages"] == 5

    def test_create(self, authenticated_client: TestClient):
        self._check(
            _create(authenticated_client, self.SINGLE), _create(authenticated_client, self.MULTI)
        )

    def test_a_typed_set_in_bulk(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/test_sets/bulk",
            json={
                "name": "Typed",
                "test_set_type": "Single-Turn",
                "tests": [{**self.SINGLE, "requirement": "Accurate"}],
            },
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        tests = authenticated_client.get(f"/test_sets/{response.json()['id']}/tests").json()
        assert [m["content"] for m in tests[0]["messages"]] == ["Refund window?"]
        assert "Harmless" in tests[0]["topic"]["name"] and "Refunds" in tests[0]["topic"]["name"]

    def test_an_update_replaces_the_prompt_and_its_answer(self, authenticated_client: TestClient):
        test = _create(authenticated_client, self.SINGLE)

        response = authenticated_client.put(
            f"/tests/{test['id']}", json={"prompt": {"content": "Return window?"}}
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        stored = authenticated_client.get(f"/tests/{test['id']}").json()
        assert [m["content"] for m in stored["messages"]] == ["Return window?"]
        assert not stored["expect"].get("replies")

    def test_a_prompt_alone_keeps_the_expected_documents(self, authenticated_client: TestClient):
        """A script written for 0.24.0 can't know about them, so it doesn't clear them."""
        documents = ["Refunds take 5 days."]
        created = authenticated_client.post(
            "/tests/", json={**WRITTEN, "expect": {"replies": [{"retrievals": documents}]}}
        ).json()
        assert created["expect"]["replies"][0]["retrievals"] == documents

        response = authenticated_client.put(
            f"/tests/{created['id']}",
            json={"prompt": {"content": "Return window?", "expected_response": "14 days"}},
        )

        assert response.status_code == 200, response.text
        reply = response.json()["expect"]["replies"][0]
        assert (reply["response"], reply["retrievals"]) == ("14 days", documents)

    def test_a_prompt_alone_keeps_the_expected_calls(self, authenticated_client: TestClient):
        calls = {"test_configuration": {"expected_tool_calls": [{"name": "lookup"}]}}
        test = _create(authenticated_client, {**self.SINGLE, **calls})

        response = authenticated_client.put(
            f"/tests/{test['id']}",
            json={"prompt": {"content": "Return window?", "expected_response": "14 days"}},
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        [reply] = authenticated_client.get(f"/tests/{test['id']}").json()["expect"]["replies"]
        assert reply["response"] == "14 days"
        assert [call["name"] for call in reply["tool_calls"]] == ["lookup"]

    def test_a_named_type_replaces_the_whole_test(self, authenticated_client: TestClient):
        test = _create(authenticated_client, self.MULTI)
        url = f"/tests/{test['id']}"

        response = authenticated_client.put(url, json=self.SINGLE)
        assert response.status_code == status.HTTP_200_OK, response.text
        stored = authenticated_client.get(url).json()
        assert stored["simulation"] is None and len(stored["messages"]) == 1

        response = authenticated_client.put(url, json=self.MULTI)
        assert response.status_code == status.HTTP_200_OK, response.text
        stored = authenticated_client.get(url).json()
        assert stored["simulation"]["goal"] == "Get a refund" and stored["messages"] == []

    def test_a_type_alone_cannot_change_a_test(self, authenticated_client: TestClient):
        test = _create(authenticated_client, self.SINGLE)
        url = f"/tests/{test['id']}"

        same = authenticated_client.put(url, json={"test_type": "Single-Turn"})
        other = authenticated_client.put(url, json={"test_type": "Multi-Turn"})

        assert same.status_code == status.HTTP_200_OK, same.text
        assert other.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_calls_sent_beside_the_prompt_replace_the_old(self, authenticated_client: TestClient):
        calls = {"test_configuration": {"expected_tool_calls": [{"name": "a"}]}}
        test = _create(authenticated_client, {**self.SINGLE, **calls})
        url = f"/tests/{test['id']}"

        authenticated_client.put(
            url, json={"prompt": {"content": "New"}, "expected_tool_calls": [{"name": "b"}]}
        )

        [reply] = authenticated_client.get(url).json()["expect"]["replies"]
        assert [call["name"] for call in reply["tool_calls"]] == ["b"]

    def test_a_category_alone_does_not_replace_the_topic(self, authenticated_client: TestClient):
        test = _create(authenticated_client, self.SINGLE)

        response = authenticated_client.put(f"/tests/{test['id']}", json={"category": "Harmful"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "category needs a topic" in response.text

    def test_both_shapes_in_one_test_is_422(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/tests/", json={**WRITTEN, "prompt": {"content": "Hi"}}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "not both" in response.text

    @pytest.mark.parametrize(
        "field, value",
        [("priority", 1), ("status_id", str(uuid.uuid4()))],
        ids=["priority", "status"],
    )
    def test_priority_and_status_point_at_tags(
        self, authenticated_client: TestClient, field, value
    ):
        response = authenticated_client.post("/tests/", json={**WRITTEN, field: value})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert f"{field} was replaced by tags" in response.text


class TestUpdate:
    def test_new_messages_replace_the_old(self, authenticated_client: TestClient):
        test = _create(authenticated_client, WRITTEN)

        response = authenticated_client.put(
            f"/tests/{test['id']}", json={"messages": [{"role": "user", "content": "Only this"}]}
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        stored = authenticated_client.get(f"/tests/{test['id']}").json()
        assert [m["content"] for m in stored["messages"]] == ["Only this"]

    def test_update_without_shape_keeps_it(self, authenticated_client: TestClient):
        test = _create(authenticated_client, SIMULATED)

        response = authenticated_client.put(f"/tests/{test['id']}", json={"language_code": "de"})
        assert response.status_code == status.HTTP_200_OK, response.text

        stored = authenticated_client.get(f"/tests/{test['id']}").json()
        assert stored["simulation"] == test["simulation"]
        assert stored["expect"] == test["expect"]

    def test_update_that_breaks_a_rule_is_422(self, authenticated_client: TestClient):
        test = _create(authenticated_client, SIMULATED)

        response = authenticated_client.put(
            f"/tests/{test['id']}", json={"simulation": {"instructions": "Hurry"}}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_a_simulated_test_without_a_goal_can_be_given_one(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        # Carried over from before the rules: it simulates but has no goal.
        test = models.Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            simulate=True,
            max_messages=3,
        )
        test_db.add(test)
        test_db.commit()

        response = authenticated_client.put(
            f"/tests/{test.id}", json={"simulation": {"goal": "Book", "max_messages": 3}}
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        stored = authenticated_client.get(f"/tests/{test.id}").json()
        assert stored["simulation"]["max_messages"] == 3
        assert stored["simulation"]["goal"] == "Book"


class TestBulk:
    def test_tests_bulk_takes_the_new_shape(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/tests/bulk", json={"tests": _bulk(WRITTEN, SIMULATED)}
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        stored = [
            authenticated_client.get(f"/tests/{test_id}").json()
            for test_id in response.json()["test_ids"]
        ]
        assert sorted(test["simulation"] is not None for test in stored) == [False, True]

    def test_tests_bulk_names_the_broken_test(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/tests/bulk", json={"tests": _bulk(WRITTEN, {"simulation": {}})}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "test[1]" in response.text

    def test_a_set_can_mix_written_and_simulated_tests(self, authenticated_client: TestClient):
        response = authenticated_client.post(
            "/test_sets/bulk", json={"name": "Mixed", "tests": _bulk(WRITTEN, SIMULATED)}
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        tests = authenticated_client.get(f"/test_sets/{response.json()['id']}/tests").json()
        assert sorted(test["simulation"] is not None for test in tests) == [False, True]


class TestProjectMetricNames:
    def test_project_metric_cannot_take_a_test_metric_name(self, authenticated_client: TestClient):
        _create(
            authenticated_client,
            {**WRITTEN, "metrics": [{"name": "Mentions the order", "class_name": "NumericJudge"}]},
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
        for name, tests in (("written", [WRITTEN]), ("mixed", [WRITTEN, SIMULATED])):
            response = authenticated_client.post(
                "/test_sets/bulk", json={"name": name, "tests": _bulk(*tests)}
            )
            assert response.status_code == status.HTTP_200_OK, response.text
            ids[name] = uuid.UUID(response.json()["id"])

        assert simulating_test_set_ids(test_db, list(ids.values())) == {ids["mixed"]}


class TestListByContent:
    """The tests grid searches and sorts on ``content``: a test's first message, else its goal."""

    def test_filter_and_sort_on_content(self, authenticated_client: TestClient):
        for body in (
            {"messages": [{"role": "user", "content": "banana bread recipe"}]},
            {"messages": [{"role": "user", "content": "apple pie recipe"}]},
            {"messages": [], "simulation": {"goal": "cherry recipe booked"}},
            {"messages": [{"role": "user", "content": "Unrelated"}]},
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
            test["messages"][0]["content"] if test["messages"] else test["simulation"]["goal"]
            for test in response.json()
        ]
        assert contents == [
            "apple pie recipe",
            "banana bread recipe",
            "cherry recipe booked",
        ]
