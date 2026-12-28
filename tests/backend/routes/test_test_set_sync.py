"""POST /test_sets/sync: a test set kept as a file, saved whole."""

import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import select

from rhesis.backend.app import models
from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.crud.test_set import get_linked_metric_ids
from tests.backend.dev_work.conftest import make_project, scoped
from tests.backend.fixtures.rls import scope_to_project

METRIC = {
    "name": "Polite",
    "evaluation_prompt": "Is the reply polite?",
    "score_type": "numeric",
    "min_score": 0,
    "max_score": 1,
    "threshold": 1,
}
REMOTE = "git@github.com:acme/shop.git"


@pytest.fixture
def project(test_db, test_org_id, authenticated_user_id):
    made = make_project(test_db, test_org_id, authenticated_user_id, f"sync-{uuid.uuid4().hex}")
    with scoped(test_db, test_org_id, authenticated_user_id, made.id):
        yield made
    scope_to_project(test_db, None)


def a_test(key, answer="21 days", **more):
    prompt = {"content": f"Question {key}", "expected_response": answer}
    return {"key": key, "prompt": prompt, **more}


@pytest.fixture
def sync(authenticated_client, project):
    def _sync(tests, *, branch="main", remote=REMOTE, status=200, **fields):
        source = {"remote_url": remote, "path": ".rhesis/test-sets/plans.yaml", "branch": branch}
        body = {
            "key": "plans",
            "name": "Plans",
            "test_set_type": "Single-Turn",
            "tests": tests,
            "source": {**source, "on_default_branch": branch == "main"},
            **fields,
        }
        response = authenticated_client.post(
            "/test_sets/sync", json=body, headers={"X-Project-Id": str(project.id)}
        )
        assert response.status_code == status, response.text
        return response.json()

    return _sync


@pytest.fixture
def get(authenticated_client, project):
    def _get(path, **params):
        response = authenticated_client.get(
            path, params=params, headers={"X-Project-Id": str(project.id)}
        )
        assert response.status_code == 200, response.text
        return response

    return _get


def stored_answer(test_db, test_id):
    return test_db.scalar(
        select(models.Prompt.expected_response)
        .join(models.Test, models.Test.prompt_id == models.Prompt.id)
        .where(models.Test.id == uuid.UUID(test_id), models.Test.deleted_at.is_(None))
    )


def ids(result, part="tests"):
    label = "key" if part == "tests" else "name"
    return {row[label]: row["id"] for row in result[part]}


def shown(get, result):
    return {t["id"] for t in get(f"/test_sets/{result['id']}/tests").json()}


def linked_metrics(test_db, result):
    return {str(i) for i in get_linked_metric_ids(test_db, uuid.UUID(result["id"]))}


def test_the_first_sync_creates_everything(sync, get, test_db):
    result = sync([a_test("a"), a_test("b")], metrics=[METRIC])
    assert result["created"] and result["shown"]
    assert [(t["key"], t["created"]) for t in result["tests"]] == [("a", True), ("b", True)]
    assert shown(get, result) == set(ids(result).values())
    assert linked_metrics(test_db, result) == {ids(result, "metrics")["Polite"]}
    stored = test_db.get(models.TestSet, uuid.UUID(result["id"]))
    assert stored.file_source["repo"] == "github.com/acme/shop"
    assert stored.attributes["metadata"]["total_tests"] == 2


def test_syncing_again_changes_nothing(sync):
    first = sync([a_test("a")], metrics=[METRIC])
    again = sync([a_test("a")], metrics=[METRIC])
    assert not again["created"]
    assert (ids(again), ids(again, "metrics")) == (ids(first), ids(first, "metrics"))
    assert not again["tests"][0]["created"] and not again["metrics"][0]["created"]


def test_an_edited_test_is_a_new_row_and_the_old_one_stays(sync, get, test_db):
    first = sync([a_test("a"), a_test("b")])
    edited = sync([a_test("a", "30 days"), a_test("b")])
    assert ids(edited)["a"] != ids(first)["a"]
    assert ids(edited)["b"] == ids(first)["b"]
    assert shown(get, edited) == set(ids(edited).values())
    assert stored_answer(test_db, ids(first)["a"]) == "21 days"
    back = sync([a_test("a"), a_test("b")])
    assert ids(back) == ids(first)


def test_a_test_gone_from_the_file_leaves_the_set(sync, get, test_db):
    first = sync([a_test("a"), a_test("b")])
    result = sync([a_test("a")])
    assert shown(get, result) == {ids(first)["a"]}
    assert test_db.get(models.Test, uuid.UUID(ids(first)["b"])).deleted_at is None


def test_a_branch_leaves_the_default_branchs_set_alone(sync, get, test_db):
    main = sync([a_test("a")], metrics=[METRIC])
    branch = sync(
        [a_test("a", "30 days"), a_test("new")],
        branch="feature",
        name="Renamed",
        metrics=[{**METRIC, "threshold": 0.5}],
    )
    assert not branch["shown"] and branch["shown_branch"] == "main"
    assert branch["name"] == "Plans"
    assert ids(branch)["a"] != ids(main)["a"]
    assert shown(get, main) == {ids(main)["a"]}
    assert linked_metrics(test_db, main) == {ids(main, "metrics")["Polite"]}
    merged = sync([a_test("a", "30 days"), a_test("new")])
    assert ids(merged) == ids(branch) and shown(get, merged) == set(ids(branch).values())


def test_the_first_branch_shows_until_the_default_branch_syncs(sync):
    assert sync([a_test("a")], branch="first")["shown"]
    assert not sync([a_test("a", "x")], branch="second")["shown"]
    assert sync([a_test("a", "y")], branch="first")["shown"]
    assert sync([a_test("a", "z")])["shown"]
    assert not sync([a_test("a", "y")], branch="first")["shown"]


def test_old_versions_stay_out_of_lists_counts_and_filters(sync, get):
    sync([a_test("a", topic="Old topic")], metrics=[METRIC])
    now = sync([a_test("a", "30 days", topic="New topic")], metrics=[{**METRIC, "threshold": 0.5}])
    sync([a_test("a", "40 days", topic="Branch topic")], branch="feature")
    tests = get("/tests/")
    assert [t["id"] for t in tests.json() if t["topic"]["name"].endswith(" topic")] == [
        ids(now)["a"]
    ]
    assert int(tests.headers["X-Total-Count"]) == len(tests.json())
    topics = get("/tests/facets").json()["topics"]
    assert "New topic" in topics and not {"Old topic", "Branch topic"} & set(topics)
    found = get("/metrics/", **{"$filter": "name eq 'Polite'"})
    assert [m["id"] for m in found.json()] == [ids(now, "metrics")["Polite"]]
    assert found.headers["X-Total-Count"] == "1"


def test_deleted_rows_come_back(sync, get, authenticated_client, project):
    first = sync([a_test("a")], metrics=[METRIC])
    headers = {"X-Project-Id": str(project.id)}
    for path in (
        f"/tests/{ids(first)['a']}",
        f"/metrics/{ids(first, 'metrics')['Polite']}",
        f"/test_sets/{first['id']}",
    ):
        assert authenticated_client.delete(path, headers=headers).status_code == 200
    again = sync([a_test("a")], metrics=[METRIC])
    assert (again["id"], ids(again)) == (first["id"], ids(first))
    assert ids(again, "metrics") == ids(first, "metrics")
    assert shown(get, again) == set(ids(first).values())


def test_a_topic_follows_the_file_without_a_new_version(sync, get):
    first = sync([a_test("a", topic="Trial")])
    again = sync([a_test("a", topic="Plans")])
    assert ids(again) == ids(first)
    assert get(f"/tests/{ids(first)['a']}").json()["topic"]["name"] == "Plans"


def test_a_branch_that_changes_a_requirement_gets_its_own_version(sync, get):
    """The requirement decides which metrics judge the test."""
    main = sync([a_test("a", requirement="Knows plans")])
    branch = sync([a_test("a", requirement="Knows prices")], branch="feature")
    names = [
        get(f"/tests/{ids(result)['a']}").json()["requirement"]["name"] for result in (main, branch)
    ]
    assert names == ["Knows plans", "Knows prices"]


def test_repositories_with_the_same_file_name_have_their_own_sets(sync):
    one = sync([a_test("a")])
    other = sync([a_test("a")], remote="https://github.com/acme/other")
    assert one["id"] != other["id"] and ids(one) != ids(other)


def test_a_set_synced_before_the_repository_had_a_remote_keeps_its_history(sync):
    before = sync([a_test("a")], remote=None)
    after = sync([a_test("a")])
    assert (after["id"], ids(after)) == (before["id"], ids(before))


def test_two_files_share_a_metric(sync):
    one = sync([a_test("a")], metrics=[METRIC])
    two = sync([a_test("a")], key="other", metrics=[METRIC])
    assert ids(one, "metrics") == ids(two, "metrics")


def test_an_edit_does_not_change_a_test_with_the_same_words(sync, test_db):
    one = sync([a_test("a")])
    two = sync([a_test("a", "30 days")], key="other")
    answers = [stored_answer(test_db, ids(result)["a"]) for result in (one, two)]
    assert answers == ["21 days", "30 days"]


def test_nothing_is_saved_when_one_part_is_refused(sync, get):
    refused = sync([a_test("a")], metrics=["No such metric"], status=400)
    assert "No such metric" in refused["detail"]
    follows = {**METRIC, "saved_target_name": "No such target"}
    assert "metric 'Polite'" in sync([a_test("a")], metrics=[follows], status=400)["detail"]


@pytest.mark.parametrize(
    "tests",
    [[], [a_test("a"), a_test("a")], [a_test("Not a key")], [{"key": "a"}]],
    ids=["no tests", "same key twice", "bad key", "empty test"],
)
def test_a_file_that_makes_no_sense_is_refused(sync, tests):
    sync(tests, status=422)


def test_a_simulated_test_keeps_its_limits(sync, test_db):
    config = {"goal": "Get a refund", "max_turns": 4}
    result = sync([{"key": "a", "test_configuration": config}], test_set_type="Multi-Turn")
    stored = test_db.get(models.Test, uuid.UUID(ids(result)["a"]))
    assert stored.test_configuration["max_turns"] == 4


EVERY_KIND = """
name: Every kind
metrics:
  - Matches the expected answer
  - {name: Fast, class_name: FieldRule, config: {field: duration_ms, op: "<=", value: 5}}
  - {name: Calls, class_name: ToolCallTrajectory, config: {match: superset}}
  - {name: Close, class_name: ResponseRule, config: {match: similar, min_similarity: 0.5}}
  - {name: Kind, evaluation_prompt: Is it kind, min_score: 0, max_score: 1, threshold: 1}
  - {name: Tone, evaluation_prompt: Which tone, categories: [a, b], passing_categories: [a]}
tests:
  - {key: one, input: Hi, expected_response: Hello, topic: Greetings, expect: {tool_calls: []}}
"""


def test_the_sdk_saves_every_kind_of_metric(authenticated_client, project, tmp_path):
    """The file as the SDK reads and sends it, into the real route."""
    from rhesis.sdk.entities.test_set import TestSet as SdkTestSet

    path = tmp_path / "every-kind.yaml"
    path.write_text(EVERY_KIND)

    def send_request(endpoint, method, url_params, data):
        response = authenticated_client.post(
            f"/{endpoint.value}/{url_params}", json=data, headers={"X-Project-Id": str(project.id)}
        )
        assert response.status_code == 200, response.text
        return response.json()

    with patch("rhesis.sdk.entities.test_set.APIClient") as client:
        client.return_value.send_request.side_effect = send_request
        first = SdkTestSet.from_yaml(path).push()
        again = SdkTestSet.from_yaml(path).push()
    assert len(first["metrics"]) == 6
    assert ids(again, "metrics") == ids(first, "metrics") and ids(again) == ids(first)


def test_it_needs_a_project(authenticated_client):
    body = {"key": "a", "name": "A", "test_set_type": "Single-Turn", "tests": [a_test("a")]}
    response = authenticated_client.post("/test_sets/sync", json=body)
    assert response.status_code == 422 and "project" in response.json()["detail"]


@pytest.mark.parametrize("missing", [Permission.TestSet.UPDATE, Permission.Metric.CREATE])
def test_it_needs_every_permission_it_uses(sync, monkeypatch, missing):
    monkeypatch.setattr(
        "rhesis.backend.app.routers.test_set.authorize",
        lambda principal, permission, **_: permission != missing,
    )
    assert str(missing) in sync([a_test("a")], metrics=[METRIC], status=403)["detail"]
