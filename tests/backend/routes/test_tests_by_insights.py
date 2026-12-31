"""Insights and the Tests page describe the runs they want instead of listing them.

Covers the ``runs`` part of POST /insights/query and POST /tests/by-insights.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.auth import rbac
from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.schemas import InsightsRunScope
from rhesis.backend.app.services.insights import ids_query

NOW = datetime.now(timezone.utc)
LAST_WEEK = {"created_after": (NOW - timedelta(days=7)).isoformat()}


@pytest.fixture
def owner(test_organization, db_user):
    return {"organization_id": test_organization.id, "user_id": db_user.id}


@pytest.fixture
def add_run(test_db, owner, db_status, db_test_configuration):
    """Add a run on the shared endpoint, with one new test per verdict. Returns the test ids."""

    def add(*verdicts, tag=None, test_fields=None, result_at=NOW, **run_fields):
        run = models.TestRun(
            test_configuration_id=db_test_configuration.id,
            status_id=db_status.id,
            **owner,
            **run_fields,
        )
        test_db.add(run)
        test_db.flush()
        if tag:
            tag_row = models.Tag(name=tag, **owner)
            test_db.add(tag_row)
            test_db.flush()
            test_db.add(
                models.TaggedItem(
                    tag_id=tag_row.id, entity_id=run.id, entity_type="TestRun", **owner
                )
            )
        ids = []
        for verdict in verdicts:
            topic = models.Topic(name=f"Topic {verdict}", **owner)
            test = models.Test(topic=topic, status_id=db_status.id, **owner, **(test_fields or {}))
            test_db.add(test)
            test_db.flush()
            test_db.add(
                models.TestResult(
                    test_id=test.id,
                    test_run_id=run.id,
                    test_configuration_id=db_test_configuration.id,
                    status_id=db_status.id,
                    execution="ok",
                    verdict=verdict,
                    created_at=result_at,
                    **owner,
                )
            )
            ids.append(str(test.id))
        test_db.flush()
        return ids

    return add


@pytest.fixture
def endpoint_filter(db_test_configuration):
    return {"endpoint_ids": [str(db_test_configuration.endpoint_id)]}


@pytest.fixture
def experiment(test_db, owner, db_project, db_test_configuration):
    row = models.Experiment(
        name="Prompt v2",
        project_id=db_project.id,
        owner_user_id=owner["user_id"],
        organization_id=owner["organization_id"],
    )
    test_db.add(row)
    test_db.flush()
    return row


@pytest.fixture
def ask(authenticated_client, endpoint_filter):
    """POST /tests/by-insights. Returns the test ids and the total."""

    def post(params=None, **insights):
        body = {"insights": {"filters": endpoint_filter, **insights}}
        response = authenticated_client.post("/tests/by-insights", json=body, params=params)
        response.raise_for_status()
        ids = sorted(row["id"] for row in response.json())
        return ids, int(response.headers["X-Total-Count"])

    return post


@pytest.fixture
def count_results(authenticated_client, endpoint_filter):
    """How many results and runs POST /insights/query counts."""

    def post(runs):
        query = {"measures": ["count"], "filters": endpoint_filter, "runs": runs}
        body = {entity: {"entity": entity, **query} for entity in ("test_result", "test_run")}
        response = authenticated_client.post("/insights/query", json=body)
        response.raise_for_status()
        rows = {entity: result["rows"] for entity, result in response.json().items()}
        return rows["test_result"][0]["count"], rows["test_run"][0]["count"]

    return post


def test_tags_match_any_and_ignore_case(add_run, ask, count_results):
    nightly = add_run("fail", tag="Nightly")
    release = add_run("fail", tag="release")
    add_run("fail")

    runs = {"tags": [" nightly", "RELEASE"]}

    assert ask(runs=runs) == (sorted(nightly + release), 2)
    assert count_results(runs) == (2, 2)
    assert count_results({"tags": ["unknown"]}) == (0, 0)


def test_experiments_can_be_left_out(add_run, ask, count_results, experiment):
    plain = add_run("fail")
    from_experiment = add_run("fail", experiment_id=experiment.id)

    assert ask(runs={"include_experiments": False}) == (plain, 1)
    assert ask(runs={}) == (sorted(plain + from_experiment), 2)
    assert count_results({"include_experiments": False}) == (1, 1)


def test_development_runs_can_be_left_out(add_run, ask, count_results):
    counted = add_run("fail") + add_run("fail", origin="cli")
    development = add_run("fail", origin="local")

    assert ask(runs={"include_dev_runs": False}) == (sorted(counted), 2)
    assert ask(runs={}) == (sorted(counted + development), 3)
    assert count_results({"include_dev_runs": False}) == (2, 2)


def test_deleted_runs_stay_out(add_run, ask, count_results):
    kept = add_run("fail")
    add_run("fail", deleted_at=NOW)

    assert ask(runs={}) == (kept, 1)
    assert count_results({}) == (1, 1)


def test_the_period_goes_by_when_the_run_started(add_run, ask, count_results):
    """A run counts as a whole: a result that came in later doesn't split it."""
    recent = add_run("fail", created_at=NOW - timedelta(days=6))
    add_run("fail", created_at=NOW - timedelta(days=8), result_at=NOW - timedelta(days=6))

    assert ask(runs=LAST_WEEK) == (recent, 1)
    assert count_results(LAST_WEEK) == (1, 1)


def test_more_runs_than_a_request_could_list(
    test_db, owner, db_status, db_test_configuration, count_results
):
    test_db.add_all(
        models.TestRun(
            test_configuration_id=db_test_configuration.id, status_id=db_status.id, **owner
        )
        for _ in range(1500)
    )
    test_db.flush()

    assert count_results({}) == (0, 1500)


def test_outcome_paging_and_filter(add_run, ask):
    passed, *failed = add_run("pass", "fail", "fail", "fail")

    assert ask(outcome="fail") == (sorted(failed), 3)
    assert ask(outcome="pass") == ([passed], 1)
    page, total = ask({"limit": 2}, outcome="fail")
    rest, _ = ask({"limit": 2, "skip": 2}, outcome="fail")
    assert (sorted(page + rest), total) == (sorted(failed), 3)
    assert ask({"$filter": "topic/name eq 'Topic pass'"}) == ([passed], 1)


def test_a_test_that_failed_in_several_runs_is_listed_once(add_run, ask, test_db):
    [test_id] = add_run("fail")
    result = test_db.query(models.TestResult).filter_by(test_id=uuid.UUID(test_id)).one()
    copy = {
        name: getattr(result, name)
        for name in ("test_id", "test_run_id", "status_id", "organization_id", "user_id")
    }
    test_db.add(models.TestResult(**copy, execution="ok", verdict="fail"))
    test_db.flush()

    assert ask(outcome="fail") == ([test_id], 1)


def test_hides_what_the_list_hides(add_run, ask, test_db, test_organization):
    metric = models.Metric(
        name="Tuned",
        evaluation_prompt="Judge it",
        score_type="numeric",
        organization_id=test_organization.id,
    )
    test_db.add(metric)
    test_db.flush()
    for fields in ({"explorer_row": True}, {"metric_id": metric.id}, {"deleted_at": NOW}):
        add_run("fail", test_fields=fields)

    assert ask() == ([], 0)


@pytest.mark.parametrize("missing", [Permission.Test.READ, Permission.Insights.READ])
def test_needs_both_permissions(authenticated_client, monkeypatch, missing):
    allowed = rbac.authorize
    monkeypatch.setattr(
        rbac,
        "authorize",
        lambda principal, capability, **kwargs: (
            str(capability) != str(missing) and allowed(principal, capability, **kwargs)
        ),
    )

    response = authenticated_client.post("/tests/by-insights", json={"insights": {}})

    assert response.status_code == 403


def test_an_unknown_filter_is_refused(authenticated_client):
    body = {"insights": {"filters": {"nope": ["x"]}}}
    assert authenticated_client.post("/tests/by-insights", json=body).status_code == 400


def test_entities_without_runs_refuse_a_run_scope(authenticated_client):
    body = {"tests": {"entity": "test", "runs": {"tags": ["nightly"]}}}
    response = authenticated_client.post("/insights/query", json=body)
    assert response.status_code == 400
    assert "no test runs" in response.json()["detail"]


def test_other_organizations_stay_out(admin_test_db, test_org_id):
    """As an admin, so only the query's own scope can leave the rows out."""
    db = admin_test_db
    other = models.Organization(name=f"Other {uuid.uuid4().hex[:8]}")
    db.add(other)
    db.flush()
    status = models.Status(name="Done", organization_id=other.id)
    test = models.Test(organization_id=other.id)
    project = models.Project(name="Theirs", organization_id=other.id)
    db.add_all([status, test, project])
    db.flush()
    endpoint = models.Endpoint(
        name="Theirs", connection_type="REST", project_id=project.id, organization_id=other.id
    )
    db.add(endpoint)
    db.flush()
    configuration = models.TestConfiguration(endpoint_id=endpoint.id, organization_id=other.id)
    db.add(configuration)
    db.flush()
    run = models.TestRun(test_configuration_id=configuration.id, organization_id=other.id)
    db.add(run)
    db.flush()
    db.add(
        models.TestResult(
            test_id=test.id,
            test_run_id=run.id,
            status_id=status.id,
            organization_id=other.id,
            execution="ok",
            verdict="fail",
        )
    )
    db.flush()

    def found_by(organization_id):
        organization_id = str(organization_id)
        test_ids = ids_query(
            db, "test_result", organization_id=organization_id, runs=InsightsRunScope()
        )
        rows = test_crud.get_tests(
            db, organization_id=organization_id, extra_filter=test_crud.with_ids(test_ids)
        )
        return [row.id for row in rows]

    assert found_by(other.id) == [test.id]
    assert test.id not in found_by(test_org_id)
