"""`rhesis pull` into the real routes: a test set made on the platform becomes a file's."""

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.crud.test_set import get_linked_metric_ids, get_linked_test_ids
from rhesis.sdk.cli import pull_command, sync_command
from rhesis.sdk.cli.common import CliError
from tests.backend.dev_work.conftest import make_project, scoped
from tests.backend.fixtures.rls import scope_to_project

SINGLE = [
    {"prompt": {"content": "How long?", "expected_response": "30 days"}, "requirement": "Knows"},
    {
        "prompt": {"content": "Who pays?"},
        "test_configuration": {"expected_tool_calls": [{"name": "lookup", "arguments": {"a": 1}}]},
        "test_parameters": {"plan": "pro"},
        "topic": "Fees",
    },
    {"prompt": {"content": "How long?", "expected_response": "2 weeks"}},
]
SIMULATED = [
    {"test_configuration": {"goal": "Get a refund", "scenario": "Angry", "max_turns": 4}},
    {"test_configuration": {"goal": "Cancel", "restrictions": "No promises"}},
]


@pytest.fixture
def project(test_db, test_org_id, authenticated_user_id):
    made = make_project(test_db, test_org_id, authenticated_user_id, f"pull-{uuid.uuid4().hex}")
    with scoped(test_db, test_org_id, authenticated_user_id, made.id):
        yield made
    scope_to_project(test_db, None)


@pytest.fixture
def api(authenticated_client, project, test_db, tmp_path):
    """The CLI's connection, into the app instead of over the network."""

    headers = {"X-Project-Id": str(project.id)}

    def read(path):
        """GET /test_sets/{id} and its /metrics, which the tests' lazy-load guard refuses."""
        test_set_id = uuid.UUID(path.split("/")[2])
        if path.endswith("/metrics"):
            linked = get_linked_metric_ids(test_db, test_set_id)
            return [{"name": test_db.get(models.Metric, metric_id).name} for metric_id in linked]
        row = test_db.get(models.TestSet, test_set_id)
        return {"id": str(row.id), "name": row.name, "description": row.description}

    def request(method, path, json_body=None):
        # A real request has a session of its own, without the rows an earlier one loaded.
        test_db.flush()
        test_db.expunge_all()
        if method == "GET" and not path.split("?")[0].endswith(("/test_sets/", "/tests")):
            return read(path)
        response = authenticated_client.request(method, path, json=json_body, headers=headers)
        if response.status_code >= 400:
            raise CliError(str(response.json()["detail"]), status=response.status_code)
        return response.json()

    return SimpleNamespace(request=request, settings=SimpleNamespace(repo_root=str(tmp_path)))


@pytest.fixture
def branch():
    """The checkout's branch, for the test to change."""
    checkout = SimpleNamespace(name="feature", remote="git@github.com:acme/shop.git")

    def source(path):
        return {
            "remote_url": checkout.remote,
            "path": f".rhesis/test-sets/{path.name}",
            "branch": checkout.name,
            "on_default_branch": checkout.name == "main",
        }

    with patch("rhesis.sdk.work_context.file_source", source):
        yield checkout


@pytest.fixture
def make(api):
    def _make(tests=SINGLE, kind="Single-Turn", name="Refund checks", **fields):
        body = {"name": name, "test_set_type": kind, "tests": tests, **fields}
        return api.request("POST", "/test_sets/bulk", body)["id"]

    return _make


def shown(test_db, test_set_id):
    return {str(i) for i in get_linked_test_ids(test_db, uuid.UUID(test_set_id))}


def synced(api):
    return next(iter(sync_command.sync_files(api, sync_command.test_set_files(api)).values()))


def edit(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


@pytest.mark.parametrize("tests, kind", [(SINGLE, "Single-Turn"), (SIMULATED, "Multi-Turn")])
def test_every_test_keeps_its_row(api, branch, make, test_db, tests, kind):
    made = make(tests, kind, metrics=["Matches the expected answer"])
    before = shown(test_db, made)

    _, saved = pull_command.pull(api, "Refund checks")

    assert saved["id"] == made and not saved["created"]
    assert {t["id"] for t in saved["tests"]} == before == shown(test_db, made)
    assert not any(t["created"] for t in saved["tests"])
    again = synced(api)
    assert (again["id"], again["tests"]) == (made, saved["tests"])


def test_the_platform_shows_what_it_did_until_the_default_branch_has_the_file(
    api, branch, make, test_db
):
    made = make()
    before = shown(test_db, made)
    path, pulled = pull_command.pull(api, made)
    assert not pulled["shown"] and pulled["shown_branch"] is None

    edit(path, "30 days", "14 days")
    on_branch = synced(api)
    assert not on_branch["shown"] and shown(test_db, made) == before
    assert sum(t["created"] for t in on_branch["tests"]) == 1

    branch.name = "main"
    merged = synced(api)
    assert merged["shown"] and merged["tests"] == [
        {**t, "created": False} for t in on_branch["tests"]
    ]
    assert shown(test_db, made) == {t["id"] for t in merged["tests"]} != before


def test_pulling_on_the_default_branch_changes_nothing_shown(api, branch, make, test_db):
    branch.name = "main"
    made = make(description="Why", metrics=["Matches the expected answer"])
    test_set = test_db.get(models.TestSet, uuid.UUID(made))
    test_set.short_description = "Short"
    test_db.flush()
    before, metrics = shown(test_db, made), get_linked_metric_ids(test_db, uuid.UUID(made))
    _, saved = pull_command.pull(api, made)
    assert saved["shown"] and shown(test_db, made) == before
    assert get_linked_metric_ids(test_db, uuid.UUID(made)) == metrics != set()
    test_set = test_db.get(models.TestSet, uuid.UUID(made))
    assert (test_set.description, test_set.short_description) == ("Why", "Short")


def test_a_pull_can_be_repeated_when_its_file_was_lost(api, branch, make):
    made = make()
    path, first = pull_command.pull(api, made)
    path.unlink()
    path, again = pull_command.pull(api, made)
    assert again["tests"] == first["tests"]
    path.unlink()
    with pytest.raises(CliError, match="already kept as .rhesis/test-sets/refund-checks.yaml"):
        pull_command.pull(api, made, "another")
    branch.remote = "git@github.com:acme/other.git"
    with pytest.raises(CliError, match="github.com/acme/shop"):
        pull_command.pull(api, made)
    assert not path.exists()


def test_a_test_of_two_sets_stays_the_first_files(api, branch, make, test_db):
    first, second = make(name="First"), make(SINGLE[:1], name="Second")
    shared = sorted(shown(test_db, first))[0]
    api.request("POST", f"/test_sets/{second}/associate", {"test_ids": [shared]})
    _, saved_first = pull_command.pull(api, first)
    _, saved_second = pull_command.pull(api, second)
    assert shared in {t["id"] for t in saved_first["tests"]}
    assert shared not in {t["id"] for t in saved_second["tests"]}
    assert [t["created"] for t in saved_second["tests"]].count(True) == 1


def test_a_name_another_file_has_is_refused(api, branch, make):
    path, _ = pull_command.pull(api, make(name="Refunds"))
    path.unlink()
    with pytest.raises(CliError, match="already another test set's file"):
        pull_command.pull(api, make(name="Refunds 2"), "refunds")


def test_garak_tests_are_refused(api, branch, make):
    made = make([{**SINGLE[0], "metadata": {"source": "garak"}}])
    with pytest.raises(CliError, match="how-long come from garak"):
        pull_command.pull(api, made)


def test_tests_with_files_are_refused(api, branch, make):
    made = make()
    with (
        patch(
            "rhesis.backend.app.services.test_set_sync.entity_ids_with_files",
            lambda _db, kind, ids: {str(i) for i in ids} if kind == "Test" else set(),
        ),
        pytest.raises(CliError, match="have attached files"),
    ):
        pull_command.pull(api, made)


def test_a_metric_the_file_would_miss_is_refused(api, branch, make, test_db):
    metric = {"evaluation_prompt": "Polite?", "score_type": "numeric", "threshold": 1}
    metric |= {"name": "Tone", "min_score": 0, "max_score": 1}
    _, newer = (api.request("POST", "/metrics/", metric) for _ in range(2))
    made = make(metrics=[newer["id"]])
    older = {str(i) for i in get_linked_metric_ids(test_db, uuid.UUID(made))}
    assert older == {newer["id"]}
    # Both were made in one transaction, so give them an order.
    test_db.get(models.Metric, uuid.UUID(newer["id"])).created_at = "2099-01-01"
    test_db.flush()
    with pytest.raises(CliError, match="would not find its metrics Tone"):
        pull_command.pull(api, made)


@pytest.mark.parametrize("change", ["edited", "added"])
def test_a_set_that_changed_meanwhile_is_refused(api, branch, make, test_db, change):
    made = make()
    real = api.request

    def request(method, path, json_body=None):
        if path == "/test_sets/sync":
            if change == "added":
                extra = next(iter(shown(test_db, make(SINGLE[:1], name="Other"))))
                real("POST", f"/test_sets/{made}/associate", {"test_ids": [extra]})
            else:
                json_body["tests"][0]["prompt"]["content"] = "Something else"
        return real(method, path, json_body)

    api.request = request
    with pytest.raises(CliError, match="Pull it again|are not what the file says"):
        pull_command.pull(api, made)
    assert test_db.get(models.TestSet, uuid.UUID(made)).key is None
