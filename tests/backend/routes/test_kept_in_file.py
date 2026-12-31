"""A test set kept in a repository's file is read-only on Rhesis once the default branch has it."""

# ruff: noqa: F811 -- fixtures imported from the sync tests

import uuid
from contextlib import contextmanager

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.auth.capabilities import Permission
from tests.backend.routes.test_test_set_sync import (  # noqa: F401
    METRIC,
    a_test,
    get,
    ids,
    project,
    sync,
)

PATH = ".rhesis/test-sets/plans.yaml"
REPO = "github.com/acme/shop"
WORDS = {"prompt": {"content": "New?", "expected_response": "Yes"}}


@pytest.fixture
def call(authenticated_client, project, test_db):
    def _call(method, path, body=None, **kwargs):
        # A real request has a session of its own, without the rows an earlier one loaded.
        test_db.flush()
        test_db.expunge_all()
        return authenticated_client.request(
            method, path, json=body, headers={"X-Project-Id": str(project.id)}, **kwargs
        )

    return _call


@pytest.fixture
def ours(call):
    """A test set made on Rhesis, and its test."""
    tests = [{**WORDS, "requirement": "Knows"}]
    body = {"name": "Ours", "test_set_type": "Single-Turn", "tests": tests}
    made = call("POST", "/test_sets/bulk", body).json()["id"]
    test_id = call("GET", f"/test_sets/{made}/tests").json()[0]["id"]
    return {"id": made, "test": test_id}


@pytest.fixture
def same_session(test_db, monkeypatch):
    """The file routes open a session of their own, which can't see uncommitted rows."""

    @contextmanager
    def _session(*_args, **_kwargs):
        yield test_db

    monkeypatch.setattr("rhesis.backend.app.routers.file.get_db_with_tenant_variables", _session)


def refused(response, repo=REPO):
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "kept_in_file"
    assert PATH in detail["message"] and PATH in detail["fix"]
    assert repo is None or repo in detail["message"]
    return detail["message"]


def edits(result, ours, prompt_id):
    """Every edit of the file's test set, one of its tests and the metric it defines."""
    test_set, test = f"/test_sets/{result['id']}", ids(result)["a"]
    metric = ids(result, "metrics")["Polite"]
    return {
        "rename the set": ("PUT", test_set, {"name": "Renamed"}),
        "link a test": ("POST", f"{test_set}/associate", {"test_ids": [ours["test"]]}),
        "unlink a test": ("POST", f"{test_set}/disassociate", {"test_ids": [test]}),
        "add a test": (
            "POST",
            "/tests/bulk",
            {
                "test_set_id": result["id"],
                "tests": [{**WORDS, "requirement": "R", "category": "C", "topic": "T"}],
            },
        ),
        "link a metric": ("POST", f"{test_set}/metrics/{metric}", None),
        "unlink a metric": ("DELETE", f"{test_set}/metrics/{metric}", None),
        "edit a test": ("PUT", f"/tests/{test}", {"topic": "Other"}),
        "delete a test": ("DELETE", f"/tests/{test}", None),
        "delete tests": ("DELETE", "/tests/bulk", {"test_ids": [test, ours["test"]]}),
        "edit its words": ("PUT", f"/prompts/{prompt_id}", {"content": "Other?"}),
        "delete its words": ("DELETE", f"/prompts/{prompt_id}", None),
        "add a test in Explorer": (
            "POST",
            f"/explorer/{result['id']}/tests",
            {"input": "New?", "output": "Yes"},
        ),
        "delete a test in Explorer": ("DELETE", f"/explorer/{result['id']}/tests/{test}", None),
        "add a topic in Explorer": ("POST", f"/explorer/{result['id']}/topics", {"path": "T"}),
        "edit a metric": ("PUT", f"/metrics/{metric}", {"name": "Rude"}),
        "delete a metric": ("DELETE", f"/metrics/{metric}", None),
    }


EDITS = list(edits({"id": 0, "tests": [{"key": "a", "id": 0}],
                    "metrics": [{"name": "Polite", "id": 0}]}, {"test": 0}, 0))  # fmt: skip


def prompt_of(test_db, test_id):
    return test_db.get(models.Test, uuid.UUID(test_id)).prompt_id


@pytest.mark.parametrize("edit", EDITS)
def test_every_edit_is_refused_and_names_the_file(sync, call, ours, test_db, edit):
    result = sync([a_test("a"), a_test("b")], metrics=[METRIC])
    method, path, body = edits(result, ours, prompt_of(test_db, ids(result)["a"]))[edit]
    refused(call(method, path, body))
    again = sync([a_test("a"), a_test("b")], metrics=[METRIC])
    assert (ids(again), again["name"]) == (ids(result), "Plans")


@pytest.mark.parametrize("edit", ["rename the set", "edit a test", "edit a metric"])
def test_a_branchs_test_set_stays_open(sync, call, ours, test_db, edit):
    result = sync([a_test("a")], metrics=[METRIC], branch="feature")
    method, path, body = edits(result, ours, prompt_of(test_db, ids(result)["a"]))[edit]
    response = call(method, path, body)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("edit", ["edit a test", "edit its words", "edit a metric"])
def test_a_branchs_edited_version_is_made_again(sync, call, ours, test_db, edit):
    """Else the file's version would say what Rhesis was told, for every branch."""
    tests = [a_test("a", requirement="Knows")]
    result = sync(tests, metrics=[METRIC], branch="feature")
    method, path, body = edits(result, ours, prompt_of(test_db, ids(result)["a"]))[edit]
    body = {"requirement": "Other"} if edit == "edit a test" else body
    assert call(method, path, body).status_code == 200

    main = sync(tests, metrics=[METRIC])

    part = "metrics" if edit == "edit a metric" else "tests"
    assert [row["created"] for row in main[part]] == [True]
    assert ids(main, part) != ids(result, part)


def test_a_test_set_pushed_from_code_has_no_file(sync, call):
    source = {"remote_url": "git@github.com:acme/shop.git", "branch": "main"}
    result = sync([a_test("a")], source={**source, "on_default_branch": True})
    listed = call("GET", "/test_sets/").json()
    assert [row["kept_in_file"] for row in listed if row["id"] == result["id"]] == [None]
    assert call("PUT", f"/test_sets/{result['id']}", {"name": "Renamed"}).status_code == 200


def test_tests_behind_an_insights_number_name_their_file(
    test_db, db_test_configuration, db_status, sync, call
):
    test = uuid.UUID(ids(sync([a_test("a")]))["a"])
    config = {"test_configuration_id": db_test_configuration.id, "status_id": db_status.id}
    run = models.TestRun(**config)
    test_db.add(run)
    test_db.flush()
    test_db.add(
        models.TestResult(
            test_id=test, test_run_id=run.id, execution="ok", verdict="fail", **config
        )
    )
    test_db.flush()
    found = call("POST", "/tests/by-insights", {"insights": {"outcome": "fail"}}).json()
    [row] = [row for row in found if row["id"] == str(test)]
    assert row["kept_in_file"]["path"] == PATH
    assert "test:update" not in row["permitted_actions"]


def test_old_versions_count_only_where_they_are_used(sync, call, test_db):
    from rhesis.backend.app.crud.report import count_tests_by_requirement

    old = sync([a_test("a", requirement="Knows")], metrics=[METRIC])
    requirement = test_db.get(models.Test, uuid.UUID(ids(old)["a"])).requirement_id
    polite = ids(old, "metrics")["Polite"]
    linked = call("POST", f"/metrics/{polite}/requirements/{requirement}")
    assert linked.status_code == 200, linked.text
    new = sync([a_test("a", "Other", requirement="Knows")], metrics=[{**METRIC, "threshold": 0}])

    assert count_tests_by_requirement(test_db, [requirement]) == {requirement: 1}
    listed = {row["id"] for row in call("GET", "/metrics/", params={"limit": 100}).json()}
    assert {polite, ids(new, "metrics")["Polite"]} <= listed


def test_improving_a_files_metric_is_refused(sync, call, authenticated_client):
    from rhesis.backend.app.routers.metric import metric_generation_model

    metric = ids(sync([a_test("a")], metrics=[METRIC]), "metrics")["Polite"]
    overrides = authenticated_client.app.dependency_overrides
    overrides[metric_generation_model] = lambda: None
    try:
        message = refused(call("POST", f"/metrics/{metric}/improve", {"prompt": "Stricter"}))
    finally:
        overrides.pop(metric_generation_model)
    assert "Metric 'Polite'" in message


def test_attachments_are_refused(sync, call, ours, same_session):
    def attach(test_id):
        return call(
            "POST",
            "/files/",
            params={"entity_id": test_id, "entity_type": "Test"},
            files={"files": ("a.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        )

    refused(attach(ids(sync([a_test("a")]))["a"]))


def test_removing_an_attachment_is_refused(
    sync, call, test_db, test_org_id, authenticated_user_id, same_session
):
    test_id = ids(sync([a_test("a")]))["a"]
    row = models.File(
        filename="a.png",
        content_type="image/png",
        size_bytes=1,
        entity_id=uuid.UUID(test_id),
        entity_type="Test",
        organization_id=uuid.UUID(str(test_org_id)),
        user_id=authenticated_user_id,
    )
    test_db.add(row)
    test_db.flush()
    refused(call("DELETE", f"/files/{row.id}"))


def test_deleting_tests_of_two_files_names_both(sync, call, ours):
    plans = sync([a_test("a"), a_test("b")])
    source = {"remote_url": None, "path": "other.yaml", "branch": "main"}
    source["on_default_branch"] = True
    other = sync([a_test("c")], key="other", source=source)
    test_ids = [*ids(plans).values(), *ids(other).values(), ours["test"]]
    message = refused(call("DELETE", "/tests/bulk", {"test_ids": test_ids}), repo=None)
    assert message == (
        f"3 of these tests are kept in {PATH}, other.yaml and can't be changed on Rhesis."
    )


def test_the_rest_of_rhesis_stays_open(sync, call, ours):
    """A file's test can join another set, and tests outside a file can change."""
    test = ids(sync([a_test("a")]))["a"]
    for response in (
        call("POST", f"/test_sets/{ours['id']}/associate", {"test_ids": [test]}),
        call("PUT", f"/tests/{ours['test']}", {"priority": 2}),
        call("PUT", f"/test_sets/{ours['id']}", {"name": "Ours again"}),
    ):
        assert response.status_code == 200, response.text


def test_a_deleted_set_no_longer_locks_its_tests(sync, call):
    """Deleting the set is how it goes away once its file is gone."""
    result = sync([a_test("a")], metrics=[METRIC])
    assert call("DELETE", f"/test_sets/{result['id']}").status_code == 200
    assert call("DELETE", f"/tests/{ids(result)['a']}").status_code == 200
    metric = ids(result, "metrics")["Polite"]
    assert call("DELETE", f"/metrics/{metric}").status_code == 200


def test_a_saved_metric_a_file_only_names_stays_open(sync, call):
    metric = call("POST", "/metrics/", {**METRIC, "name": "Saved"}).json()["id"]
    sync([a_test("a")], metrics=["Saved"])
    response = call("PUT", f"/metrics/{metric}", {"description": "Clearer"})
    assert response.status_code == 200, response.text


def test_what_the_api_offers_matches_what_it_refuses(sync, get, ours):
    result = sync([a_test("a")], metrics=[METRIC])
    kept = {"repo": REPO, "path": PATH}

    sets = {row["id"]: row for row in get("/test_sets/").json()}
    assert sets[result["id"]]["kept_in_file"] == kept
    assert Permission.TestSet.UPDATE not in sets[result["id"]]["permitted_actions"]
    assert Permission.TestSet.DELETE in sets[result["id"]]["permitted_actions"]
    assert sets[ours["id"]]["kept_in_file"] is None
    assert Permission.TestSet.UPDATE in sets[ours["id"]]["permitted_actions"]

    tests = {row["id"]: row for row in get("/tests/").json()}
    of_the_set = get(f"/test_sets/{result['id']}/tests").json()
    for row in (tests[ids(result)["a"]], *of_the_set):
        assert row["kept_in_file"] == kept
        assert not {Permission.Test.UPDATE, Permission.Test.DELETE} & set(row["permitted_actions"])
    assert tests[ours["test"]]["kept_in_file"] is None
    assert Permission.Test.DELETE in tests[ours["test"]]["permitted_actions"]

    one = get(f"/tests/{ids(result)['a']}").json()
    assert one["kept_in_file"] == kept

    metric = get(f"/metrics/{ids(result, 'metrics')['Polite']}").json()
    assert metric["kept_in_file"] == kept
    assert Permission.Metric.UPDATE not in metric["permitted_actions"]


def test_a_branchs_set_is_offered_for_editing(sync, get):
    result = sync([a_test("a")], branch="feature")
    row = next(r for r in get("/test_sets/").json() if r["id"] == result["id"])
    assert row["kept_in_file"] is None
    assert Permission.TestSet.UPDATE in row["permitted_actions"]


def test_a_requirement_the_file_defines(sync, call):
    judge = {**METRIC, "name": "Once"}
    said = {"name": "Refunds once", "description": "Once\n", "metrics": [judge]}
    tests = [a_test("a", requirement="Refunds once")]
    result = sync(tests, metrics=[METRIC], requirements=[said])
    [defined] = result["requirements"]
    path, metric = f"/requirements/{defined['id']}", defined["metrics"][0]["id"]
    polite = ids(result, "metrics")["Polite"]

    row = call("GET", path).json()
    assert (row["kept_in_file"]["path"], row["file_metric_ids"]) == (PATH, [metric])
    assert call("GET", f"/metrics/{metric}").json()["kept_in_file"]["path"] == PATH

    refused(call("PUT", path, {"description": "Twice"}))
    refused(call("PUT", path, {"name": "Other"}))
    refused(call("DELETE", path))
    refused(call("DELETE", f"{path}/metrics/{metric}"))
    refused(call("DELETE", f"/metrics/{metric}/requirements/{defined['id']}"))
    refused(call("PUT", f"/metrics/{metric}", {"name": "Twice"}))

    unchanged = {"name": "Refunds once", "description": "Once", "impact_id": None}
    assert call("PUT", path, unchanged).status_code == 200
    assert call("POST", f"{path}/metrics/{polite}").status_code == 200
    assert call("DELETE", f"{path}/metrics/{polite}").status_code == 200

    assert call("DELETE", f"/test_sets/{result['id']}").status_code == 200
    assert call("PUT", path, {"description": "Twice"}).status_code == 200


def test_a_requirement_only_a_branch_defines_stays_open(sync, call):
    tests = [a_test("a", requirement="Refunds once")]
    result = sync(tests, requirements=[{"name": "Refunds once"}], branch="feature")
    path = f"/requirements/{result['requirements'][0]['id']}"
    assert call("GET", path).json()["kept_in_file"] is None
    assert call("PUT", path, {"description": "Mine"}).status_code == 200
