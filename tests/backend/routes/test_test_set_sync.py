"""POST /test_sets/sync: a test set kept as a file, saved whole, and runs of its versions."""

import uuid
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from rhesis.backend.app import models
from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.crud.test_set import get_linked_metric_ids
from rhesis.backend.app.services import test_set_sync
from rhesis.backend.app.services.code_metric import on_save, review
from tests.backend.dev_work.conftest import make_project, scoped
from tests.backend.fixtures.rls import scope_to_org, scope_to_project
from tests.backend.fixtures.test_setup import create_test_organization_and_user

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


def _source(branch="main", on_default_branch=False):
    path = ".rhesis/test-sets/plans.yaml"
    return {
        "remote_url": REMOTE,
        "path": path,
        "branch": branch,
        "on_default_branch": on_default_branch,
    }


def test_a_copy_of_the_default_branch_that_isnt_the_remotes_changes_nothing(sync, get):
    """Someone on main with an edit that isn't pushed, or an old checkout."""
    pushed = sync([a_test("a")])
    edited = sync([a_test("a", "99 days")], source=_source())
    assert not edited["shown"] and edited["shown_branch"] == "main"
    assert shown(get, pushed) == {ids(pushed)["a"]}


def test_unpushed_work_shows_until_the_default_branch_has_the_file(sync):
    assert sync([a_test("a")], source=_source())["shown"]
    assert sync([a_test("a", "x")], source=_source())["shown"]
    assert sync([a_test("a", "y")])["shown"]
    assert not sync([a_test("a", "x")], source=_source())["shown"]


def test_a_branch_that_says_the_same_is_shown(sync):
    sync([a_test("a")], metrics=[METRIC])
    assert sync([a_test("a")], branch="feature", metrics=[METRIC])["shown"]
    assert not sync([a_test("a")], branch="feature", metrics=[METRIC], name="Other")["shown"]
    assert not sync([a_test("a")], branch="feature")["shown"]


def test_the_default_branch_hears_of_the_repositorys_other_files(sync):
    sync([a_test("a")])
    other_repo = {**_source(on_default_branch=True), "remote_url": "https://github.com/acme/x"}
    sync([a_test("a")], key="elsewhere", source=other_repo)
    sync([a_test("a")], key="draft", branch="feature")
    path = ".rhesis/test-sets/refunds.yaml"
    source = {**_source(on_default_branch=True), "path": path}
    main = sync([a_test("a")], key="refunds", name="Refunds", source=source)
    assert main["other_files"] == [{"name": "Plans", "path": ".rhesis/test-sets/plans.yaml"}]
    assert sync([a_test("a")], branch="feature")["other_files"] == []


def test_old_versions_stay_out_of_lists_counts_and_filters(sync, get):
    sync([a_test("a", topic="Old topic")], metrics=[METRIC])
    now = sync([a_test("a", "30 days", topic="New topic")], metrics=[{**METRIC, "threshold": 0.5}])
    sync([a_test("a", "40 days", topic="Branch topic")], branch="feature")
    tests = get("/tests/")
    # Other tests can leave one without a topic.
    with_topic = [t for t in tests.json() if t["topic"]]
    assert [t["id"] for t in with_topic if t["topic"]["name"].endswith(" topic")] == [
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
    for path in (  # the set first: until then its file keeps the rest read-only
        f"/test_sets/{first['id']}",
        f"/tests/{ids(first)['a']}",
        f"/metrics/{ids(first, 'metrics')['Polite']}",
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

    def send_request(endpoint, method, url_params, data, **_):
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


@pytest.mark.parametrize(
    "missing",
    [Permission.TestSet.UPDATE, Permission.Metric.CREATE, Permission.Requirement.UPDATE],
)
def test_it_needs_every_permission_it_uses(sync, monkeypatch, missing):
    monkeypatch.setattr(
        "rhesis.backend.app.routers.test_set.authorize",
        lambda principal, permission, **_: permission != missing,
    )
    requirements = [{"name": "Polite tone", "metrics": [METRIC]}]
    refused = sync([a_test("a")], requirements=requirements, status=403)
    assert str(missing) in refused["detail"]


def test_a_new_code_metric_is_reviewed_and_run_once(sync, monkeypatch):
    code = "def evaluate(output):\n    return True\n"
    metric = {**METRIC, "name": "Code", "class_name": "CodeMetric", "config": {"code": code}}
    monkeypatch.setattr(get_application_settings(), "code_runner_url", "http://runner")
    monkeypatch.setattr(on_save, "_first_run_warnings", lambda _code: ["It failed"])
    model = MagicMock()
    model.generate.return_value = {"verdict": "ok", "findings": []}
    monkeypatch.setattr(review, "resolve_default_hosted_model", lambda *a, **k: model)

    first = sync([a_test("a")], metrics=[metric])
    assert "metric 'Code': It failed" in first["warnings"]
    sync([a_test("a")], metrics=[metric])
    assert model.generate.call_count == 1

    model.generate.return_value = {"verdict": "malicious", "findings": [{"reason": "Bad"}]}
    changed = {**metric, "config": {"code": code + "# more\n"}}
    assert "metric 'Code'" in sync([a_test("a")], metrics=[changed], status=400)["detail"]


def test_only_so_many_new_code_metrics_at_once(sync, monkeypatch):
    monkeypatch.setattr(test_set_sync, "MAX_NEW_CODE_METRICS", 1)
    code = "def evaluate(output):\n    return True\n"
    metrics = [
        {**METRIC, "name": name, "class_name": "CodeMetric", "config": {"code": code}}
        for name in ("One", "Two")
    ]
    refused = sync([a_test("a")], metrics=metrics, status=400)
    assert "at most 1 new code metrics" in refused["detail"]


# --- Runs ---------------------------------------------------------------------------------


@pytest.fixture
def endpoint(test_db, project, test_org_id, authenticated_user_id):
    made = models.Endpoint(
        name="Shop",
        connection_type="REST",
        url="https://shop.example.com",
        environment="development",
        config_source="manual",
        project_id=project.id,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(made)
    test_db.flush()
    return made


@pytest.fixture
def start(authenticated_client, project, endpoint, test_db):
    """Start a run through the route; only the worker's job and the model check are left out."""

    def _start(result, *, versions=True, path=None, status=200, **body):
        if versions:
            body["versions"] = versions_of(result)
        path = path or f"/test_sets/{result['id']}/execute/{endpoint.id}"
        with (
            patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="job")),
            patch("rhesis.backend.jobs.execution.run.check_run_models"),
        ):
            response = authenticated_client.post(
                path, json=body, headers={"X-Project-Id": str(project.id)}
            )
        assert response.status_code == status, response.text
        if status != 200:
            return response.json()
        found = uuid.UUID(response.json()["test_configuration_id"])
        return test_db.get(models.TestConfiguration, found)

    return _start


def versions_of(result):
    given = {r["id"]: [m["id"] for m in r["metrics"]] for r in result["requirements"]}
    listed = {part: [row["id"] for row in result[part]] for part in ("tests", "metrics")}
    return {**listed, "requirements": given} if given else listed


def run_of(test_db, config):
    return test_db.scalar(
        select(models.TestRun).where(models.TestRun.test_configuration_id == config.id)
    )


def reloaded(test_db, config):
    """With what a worker may load lazily, which the tests' guard refuses."""
    with_tests = selectinload(models.TestConfiguration.test_set).selectinload(models.TestSet.tests)
    test_db.expire_all()
    return test_db.scalar(
        select(models.TestConfiguration)
        .where(models.TestConfiguration.id == config.id)
        .options(with_tests)
    )


def executed(test_db, config):
    """The ids of the tests and metrics the worker takes for this configuration."""
    from rhesis.backend.jobs.execution import orchestration
    from rhesis.backend.jobs.execution.executors.data import get_test_metrics

    config = reloaded(test_db, config)
    with patch.object(orchestration, "execute_tests_as_batch") as batch:
        orchestration.execute_test_cases(test_db, config, MagicMock())
    tests = batch.call_args.args[3]
    metrics = get_test_metrics(
        tests[0],
        test_db,
        str(config.organization_id),
        test_set=config.test_set,
        test_configuration=config,
    )
    return {str(t.id) for t in tests}, {str(m.id) for m in metrics}


STRICT = {**METRIC, "evaluation_prompt": "Is the reply very polite?"}


@pytest.fixture
def two_branches(sync):
    """One test and the metric edited on a branch, one test the same on both."""
    main = sync([a_test("a"), a_test("same")], metrics=[METRIC])
    branch = sync([a_test("a", "30 days"), a_test("same")], branch="feature", metrics=[STRICT])
    return main, branch


def test_two_branches_run_their_own_versions(two_branches, start, test_db):
    main, branch = two_branches
    configs = [start(main), start(branch)]
    for config, result in zip(configs, two_branches, strict=True):
        tests, metrics = (set(ids(result, part).values()) for part in ("tests", "metrics"))
        assert executed(test_db, config) == (tests, metrics)
        plan = run_of(test_db, config).attributes["metric_plan"]
        assert set(plan["test_order"]) == tests
        assert {m["id"] for group in plan["requirements"] for m in group["metrics"]} == metrics
    assert ids(main)["same"] == ids(branch)["same"] and ids(main)["a"] != ids(branch)["a"]


def test_a_run_without_versions_takes_what_the_set_shows(two_branches, start, test_db):
    main, branch = two_branches
    tests, metrics = executed(test_db, start(branch, versions=False))
    assert tests == set(ids(main).values()) and metrics == set(ids(main, "metrics").values())


def test_a_later_sync_does_not_change_a_started_run(sync, start, test_db):
    first = sync([a_test("a")], metrics=[METRIC])
    config = start(first)
    sync([a_test("a", "14 days")], metrics=[STRICT])
    assert executed(test_db, config)[0] == set(ids(first).values())


def test_a_file_without_metrics_is_not_judged_by_the_sets(sync, start, test_db):
    sync([a_test("a")], metrics=[METRIC])
    config = start(sync([a_test("a", "30 days")], branch="feature"))
    assert executed(test_db, config)[1] == set()
    assert config.attributes["metrics_source"] == "requirement"


def test_the_run_counts_its_own_tests(sync, start, test_db):
    sync([a_test("a")])
    config = start(sync([a_test("a"), a_test("b"), a_test("c")], branch="feature"))
    assert run_of(test_db, config).attributes["total_tests"] == 3


def test_a_rescore_keeps_the_versions(two_branches, start, test_db):
    _, branch = two_branches
    run = run_of(test_db, start(branch))
    again = start(branch, versions=False, path=f"/test_runs/{run.id}/rescore")
    assert again.attributes["versions"] == versions_of(branch)


def test_reusing_outputs_keeps_the_versions(two_branches, start, test_db):
    """And finds the branch's outputs, though the set shows another version."""
    _, branch = two_branches
    first = start(branch)
    run = run_of(test_db, first)
    for test_id in ids(branch).values():
        test_db.add(
            models.TestResult(
                test_run_id=run.id,
                test_configuration_id=first.id,
                test_id=uuid.UUID(test_id),
                test_output={"output": "30 days"},
                organization_id=run.organization_id,
                user_id=run.user_id,
                project_id=run.project_id,
            )
        )
    test_db.flush()
    again = start(branch, versions=False, reference_test_run_id=str(run.id))
    assert again.attributes["versions"] == versions_of(branch)


def test_versions_of_another_set_are_refused(sync, start):
    result = sync([a_test("a")])
    other = sync([a_test("a")], key="other")
    problem = start({**result, "tests": other["tests"]}, status=400)
    assert "1 of the 1 test versions are not in 'Plans'" in problem["detail"]


def test_an_unknown_metric_version_is_refused(sync, start):
    result = sync([a_test("a")])
    problem = start({**result, "metrics": [{"id": str(uuid.uuid4())}]}, status=400)
    assert "No metric" in problem["detail"]


def test_execution_options_cannot_smuggle_versions(two_branches, start):
    _, branch = two_branches
    options = {"execution_mode": "Parallel", "versions": versions_of(branch)}
    assert "versions" not in start(branch, versions=False, execution_options=options).attributes


def test_the_run_list_leaves_the_ids_out(two_branches, start, get):
    start(two_branches[1])
    runs = get("/test_runs/").json()
    assert runs and all("versions" not in r["test_configuration"]["attributes"] for r in runs)


def test_the_holdout_is_the_shown_branchs(sync, test_db):
    main = sync([a_test("a")], holdout=0.25)
    branch = sync([a_test("a")], branch="feature", holdout=0.5)
    assert (main["holdout"], branch["holdout"]) == (0.25, 0.5)
    stored = test_db.get(models.TestSet, uuid.UUID(main["id"]))
    assert stored.file_source["holdout"] == 0.25
    assert sync([a_test("a")])["holdout"] is None
    test_db.refresh(stored)
    assert stored.file_source["holdout"] is None


@pytest.mark.parametrize("holdout", [0, 1, -0.1, 25])
def test_a_holdout_is_a_share(sync, holdout):
    sync([a_test("a")], holdout=holdout, status=422)


@pytest.fixture
def theirs(test_db, test_org_id):
    """A test set, test and metric of another organization. Made before the project's scope."""
    suffix = uuid.uuid4().hex[:8]
    org, user, _ = create_test_organization_and_user(
        test_db, f"Outsider {suffix}", f"out_{suffix}@rhesis-test.com", "Out"
    )
    owner = {"organization_id": org.id, "user_id": user.id}
    scope_to_org(test_db, str(org.id))
    rows = {
        "set": models.TestSet(name="Theirs", **owner),
        "test": models.Test(**owner),
        "metric": models.Metric(
            name="Their metric", evaluation_prompt="?", score_type="numeric", **owner
        ),
    }
    test_db.add_all(rows.values())
    test_db.flush()
    found = {name: str(row.id) for name, row in rows.items()}
    scope_to_org(test_db, test_org_id)
    scope_to_project(test_db, None)
    return found


def test_another_organizations_test_set_cannot_be_pulled(theirs, sync):
    pulled = {"test_set_id": theirs["set"], "tests": {"a": theirs["test"]}}
    refused = sync([a_test("a")], pulled_from=pulled, status=400)
    assert "Theirs" not in refused["detail"]


@pytest.mark.parametrize("part", ["test", "metric"])
def test_another_organizations_versions_do_not_run(theirs, sync, start, part):
    mine = sync([a_test("a")], metrics=[METRIC])
    start({**mine, f"{part}s": [{"id": theirs[part]}]}, status=400)


# --- Requirements ---------------------------------------------------------------------------

ONCE = {**METRIC, "name": "One refund"}


def refunds(*metrics, **more):
    return {"name": "Refunds once", "metrics": list(metrics), **more}


@pytest.fixture
def requirement(test_db):
    """The requirement with this name, as Rhesis has it now."""

    def _get(name="Refunds once"):
        test_db.expire_all()
        return test_db.scalar(
            select(models.Requirement)
            .where(models.Requirement.name == name, models.Requirement.deleted_at.is_(None))
            .options(selectinload(models.Requirement.metrics))
        )

    return _get


def judged(requirement):
    return {metric.name for metric in requirement.metrics}


def judges(test_db, config, result, key):
    """The names of the metrics that judge one test of a run."""
    from rhesis.backend.jobs.execution.executors.data import get_test_metrics

    config = reloaded(test_db, config)
    test = test_db.get(models.Test, uuid.UUID(ids(result)[key]))
    found = get_test_metrics(
        test, test_db, str(config.organization_id), None, config.test_set, config
    )
    return {metric.name for metric in found}


TWO = [a_test("a", requirement="Refunds once"), a_test("b", requirement="Polite tone")]


@pytest.mark.parametrize("versions", [True, False])
def test_a_requirements_metrics_judge_its_tests_too(sync, start, test_db, versions):
    requirements = [refunds(ONCE), {"name": "Polite tone", "metrics": [{**METRIC, "name": "Kind"}]}]
    result = sync(TWO, metrics=[METRIC], requirements=requirements)
    config = start(result, versions=versions)
    assert judges(test_db, config, result, "a") == {"Polite", "One refund"}
    assert judges(test_db, config, result, "b") == {"Polite", "Kind"}
    plan = run_of(test_db, config).attributes["metric_plan"]
    judging = {g["name"]: {m["name"] for m in g["metrics"]} for g in plan["requirements"]}
    assert judging == {
        "Refunds once": {"Polite", "One refund"},
        "Polite tone": {"Polite", "Kind"},
    }


def test_a_test_the_file_gives_no_metric_keeps_its_requirements(
    sync, start, call_link, test_db, requirement
):
    first = sync(TWO, metrics=[METRIC])
    call_link(requirement("Polite tone"), ids(first, "metrics")["Polite"])
    result = sync(TWO, requirements=[refunds(ONCE)])
    config = start(result)
    assert judges(test_db, config, result, "a") == {"One refund"}
    assert judges(test_db, config, result, "b") == {"Polite"}


@pytest.fixture
def call_link(authenticated_client, project):
    def _link(requirement, metric_id):
        response = authenticated_client.post(
            f"/requirements/{requirement.id}/metrics/{metric_id}",
            headers={"X-Project-Id": str(project.id)},
        )
        assert response.status_code == 200, response.text

    return _link


def test_only_the_default_branch_changes_the_requirement(sync, start, requirement, test_db):
    main = sync(TWO, requirements=[refunds(ONCE, description="Once")])
    assert (requirement().description, judged(requirement())) == ("Once", {"One refund"})

    said = refunds({**ONCE, "name": "Never twice"}, description="Never twice")
    branch = sync(TWO, requirements=[said], branch="feature")
    assert not branch["shown"] and ids(branch) == ids(main)
    assert (requirement().description, judged(requirement())) == ("Once", {"One refund"})
    assert judges(test_db, start(branch), branch, "a") == {"Never twice"}
    assert judges(test_db, start(main), main, "a") == {"One refund"}

    sync(TWO, requirements=[said])
    assert (requirement().description, judged(requirement())) == ("Never twice", {"Never twice"})


def test_a_branch_that_only_changes_a_requirement_is_not_shown(sync):
    sync(TWO, requirements=[refunds(ONCE, description="Once")])
    same = refunds(ONCE, description="Once")
    assert sync(TWO, requirements=[same], branch="feature")["shown"]
    assert not sync(TWO, requirements=[{**same, "description": "Twice"}], branch="feature")["shown"]
    assert not sync(TWO, requirements=[{**same, "metrics": []}], branch="feature")["shown"]


def test_a_sync_removes_only_the_files_own_links(sync, call_link, requirement, test_db):
    first = sync(TWO, metrics=[METRIC], requirements=[refunds(ONCE, description="Once")])
    call_link(requirement(), ids(first, "metrics")["Polite"])
    sync(TWO, metrics=[METRIC])
    assert judged(requirement()) == {"Polite"}
    assert requirement().description == "Once"


def test_a_link_another_file_gives_stays(sync, requirement):
    source = {"path": "other.yaml", "branch": "main", "remote_url": REMOTE}
    source["on_default_branch"] = True
    sync(TWO, requirements=[refunds(ONCE)])
    sync(TWO, requirements=[refunds(ONCE)], key="other", source=source)
    sync(TWO)
    assert judged(requirement()) == {"One refund"}
    sync(TWO, key="other", source=source)
    assert judged(requirement()) == set()


def test_a_metric_can_be_named_where_the_file_defines_it_elsewhere(sync):
    requirements = [refunds(ONCE), {"name": "Polite tone", "metrics": ["one refund"]}]
    result = sync(TWO, requirements=requirements)
    first, second = (r["metrics"] for r in result["requirements"])
    assert [m["id"] for m in first] == [m["id"] for m in second]


def test_a_renamed_requirement_does_not_keep_the_files_tests(sync, start, requirement, test_db):
    sync(TWO)
    requirement().name = "Renamed"
    test_db.flush()
    result = sync(TWO, requirements=[refunds(ONCE)])
    assert judges(test_db, start(result), result, "a") == {"One refund"}


def test_a_rescore_keeps_the_requirements_metrics(sync, start, test_db):
    sync(TWO, requirements=[refunds(ONCE)])
    branch = sync(TWO, requirements=[refunds({**ONCE, "name": "New"})], branch="feature")
    run = run_of(test_db, start(branch))
    again = start(branch, versions=False, path=f"/test_runs/{run.id}/rescore")
    assert judges(test_db, again, branch, "a") == {"New"}


def test_two_requirements_of_one_name_are_refused(sync):
    said = [refunds(), refunds(name="refunds ONCE")]
    assert "two requirements" in str(sync(TWO, requirements=said, status=422))


def from_file(path, branch="main"):
    source = {"path": path, "branch": branch, "remote_url": REMOTE}
    return {**source, "on_default_branch": branch == "main"}


def test_a_push_from_code_keeps_its_links(sync, requirement):
    for _ in range(2):
        sync(TWO, requirements=[refunds(ONCE)], source=from_file(None))
        assert judged(requirement()) == {"One refund"}


def test_a_link_made_on_rhesis_stays_when_a_file_drops_the_metric(
    sync, authenticated_client, project, call_link, requirement
):
    headers = {"X-Project-Id": str(project.id)}
    saved = {**METRIC, "name": "Saved one"}
    metric = authenticated_client.post("/metrics/", json=saved, headers=headers).json()
    sync(TWO)
    call_link(requirement(), metric["id"])
    sync(TWO, requirements=[refunds("Saved one")])
    sync(TWO, requirements=[refunds()])
    assert judged(requirement()) == {"Saved one"}


def test_another_file_can_name_a_requirements_metric(sync):
    given = sync(TWO, requirements=[refunds(ONCE)])["requirements"][0]["metrics"][0]["id"]
    other = sync(TWO, key="other", metrics=["one refund"], source=from_file("other.yaml"))
    assert ids(other, "metrics") == {"One refund": given}


def test_a_deleted_files_links_go_with_the_next_sync(
    sync, authenticated_client, project, requirement
):
    old = sync(TWO, requirements=[refunds(ONCE)])
    renamed = {"key": "other", "source": from_file("other.yaml")}
    renamed["requirements"] = [refunds({**ONCE, "name": "Second"})]
    sync(TWO, **renamed)
    headers = {"X-Project-Id": str(project.id)}
    authenticated_client.delete(f"/test_sets/{old['id']}", headers=headers)
    sync(TWO, **renamed)
    assert judged(requirement()) == {"Second"}


def test_a_deleted_requirement_comes_back_for_earlier_runs(
    sync, start, authenticated_client, project, requirement, test_db
):
    file = {"metrics": [METRIC], "requirements": [refunds(ONCE)], "branch": "feature"}
    result = sync(TWO, **file)
    run = run_of(test_db, start(result))
    path = f"/requirements/{requirement().id}"
    headers = {"X-Project-Id": str(project.id)}
    assert authenticated_client.delete(path, headers=headers).status_code == 200
    sync(TWO, **file)
    again = start(result, versions=False, path=f"/test_runs/{run.id}/rescore")
    assert judges(test_db, again, result, "a") == {"Polite", "One refund"}


def test_a_branch_leaves_the_default_branchs_tests_on_their_requirement(
    sync, start, requirement, test_db
):
    main = sync(TWO)
    requirement().name = "Renamed"
    test_db.flush()
    branch = sync(TWO, requirements=[refunds(ONCE)], branch="feature")
    test = test_db.get(models.Test, uuid.UUID(ids(main)["a"]))
    assert test.requirement_id == requirement("Renamed").id
    assert judges(test_db, start(branch), branch, "a") == {"One refund"}


def test_a_requirement_every_project_sees_keeps_its_links(sync, requirement, test_db):
    """Another project's file may give them, which this sync can't see."""
    sync(TWO, requirements=[refunds(ONCE)])
    requirement().project_id = None
    test_db.flush()
    sync(TWO, requirements=[refunds()])
    assert judged(requirement()) == {"One refund"}


def test_the_preflight_checks_the_requirements_metrics(sync, test_db, test_org_id):
    from rhesis.backend.app.services.preflight.checks import _resolve_check_metrics

    result = sync(TWO, metrics=[METRIC], requirements=[refunds(ONCE)])
    found = _resolve_check_metrics(
        test_db, uuid.UUID(result["id"]), "use_test_set", None, test_org_id
    )
    assert {metric.name for metric in found} == {"Polite", "One refund"}


def test_a_run_says_it_took_metrics_from_both(sync, start, test_db):
    both = sync(TWO, metrics=[METRIC], requirements=[refunds(ONCE)])
    for versions in (True, False):
        config = start(both, versions=versions)
        assert config.attributes["metrics_source"] == "test_set_and_requirement"
    only = sync(TWO, requirements=[refunds(ONCE)])
    for versions in (True, False):
        assert start(only, versions=versions).attributes["metrics_source"] == "requirement"


def test_a_metrics_requirements_say_which_metrics_a_file_gives(sync, get):
    result = sync(TWO, requirements=[refunds(ONCE)])
    metric_id = result["requirements"][0]["metrics"][0]["id"]
    [found] = get(f"/metrics/{metric_id}/requirements/").json()
    assert found["file_metric_ids"] == [metric_id]
    assert found["kept_in_file"]["path"] == ".rhesis/test-sets/plans.yaml"


def test_a_sync_warns_of_a_requirement_another_repository_defines_differently(sync):
    ours = {"requirements": [refunds(ONCE, description="Once")]}
    elsewhere = {"remote": "git@github.com:acme/billing.git", "key": "bills"}
    assert sync(TWO, **ours)["warnings"] == []
    assert sync(TWO, **elsewhere, **ours)["warnings"] == []
    changed = {"requirements": [refunds(ONCE, description="Never twice")]}
    assert sync(TWO, branch="feature", **changed)["warnings"] == []
    [warning] = sync(TWO, **changed)["warnings"]
    assert "'Refunds once' is defined differently in .rhesis/test-sets/plans.yaml" in warning
    assert "github.com/acme/billing" in warning
    [warning] = sync(TWO, **elsewhere, **ours)["warnings"]
    assert "github.com/acme/shop" in warning
