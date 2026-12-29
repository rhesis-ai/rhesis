"""Starting a re-score of a test run, the execute route refusing the old reuse field, and the
last-run lookup the run drawer re-scores from."""

import uuid
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.services.rescore import InvalidRescore, rescore_test_run
from rhesis.backend.app.services.test_set import get_last_completed_test_run
from tests.backend.fixtures.outputs import reply
from tests.backend.fixtures.rls import scope_to_project

_DISPATCH = "rhesis.backend.app.services.test_run_launch.dispatch_run"
_PLAN_MODELS = "rhesis.backend.jobs.execution.run.plan_run_for_user"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_or_create_status(db, name, org_id, user_id):
    """Get or create a Status record."""
    status = (
        db.query(models.Status)
        .filter(
            models.Status.name == name,
            models.Status.organization_id == org_id,
        )
        .first()
    )
    if status:
        return status
    status = models.Status(
        name=name,
        organization_id=org_id,
        user_id=user_id,
    )
    db.add(status)
    db.flush()
    return status


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def db_test_set(test_db, test_org_id, authenticated_user_id):
    """Create a test set with one associated test."""
    test_set = models.TestSet(
        name=f"Reuse Test Set {uuid.uuid4().hex[:8]}",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(test_set)
    test_db.flush()

    test = models.Test(
        messages=[{"role": "user", "content": "Hi"}],
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(test)
    test_db.flush()
    test_db.execute(
        models.test_test_set_association.insert().values(
            test_id=test.id,
            test_set_id=test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
    )
    test_db.flush()
    return test_set


@pytest.fixture
def db_project(test_db, test_org_id, authenticated_user_id):
    """Create a project."""
    project = models.Project(
        name=f"Reuse Project {uuid.uuid4().hex[:8]}",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(project)
    test_db.flush()

    scope_to_project(test_db, project.id)

    return project


@pytest.fixture
def db_endpoint(test_db, test_org_id, authenticated_user_id, db_project):
    """Create an endpoint."""
    endpoint = models.Endpoint(
        name=f"Reuse Endpoint {uuid.uuid4().hex[:8]}",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        project_id=db_project.id,
        connection_type="rest",
        url="https://example.com/api",
    )
    test_db.add(endpoint)
    test_db.flush()
    return endpoint


@pytest.fixture
def db_test_run(
    test_db,
    test_org_id,
    authenticated_user_id,
    db_test_set,
    db_endpoint,
):
    """Create a completed test run."""
    completed_status = _get_or_create_status(
        test_db, "Completed", test_org_id, authenticated_user_id
    )
    run = models.TestRun(
        test_set_id=db_test_set.id,
        endpoint_id=db_endpoint.id,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        status_id=completed_status.id,
        name=f"Reference Run {uuid.uuid4().hex[:8]}",
    )
    test_db.add(run)
    test_db.flush()
    return run


@pytest.fixture
def db_test_results(test_db, test_org_id, authenticated_user_id, db_test_run):
    """Create test results for the test run."""
    passed_status = _get_or_create_status(test_db, "Pass", test_org_id, authenticated_user_id)
    failed_status = _get_or_create_status(test_db, "Fail", test_org_id, authenticated_user_id)

    results = []
    for i in range(3):
        result = models.TestResult(
            test_run_id=db_test_run.id,
            test_id=None,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=passed_status.id if i < 2 else failed_status.id,
            execution="ok",
            verdict="pass" if i < 2 else "fail",
            test_output=reply(f"response {i}").dumped(),
        )
        test_db.add(result)
        results.append(result)
    test_db.flush()
    return results


@pytest.fixture
def db_source_result(test_db, test_org_id, authenticated_user_id, db_test_set, db_test_run):
    """A result of the source run for the set's test, which a re-score judges again."""
    test_id = test_db.execute(
        models.test_test_set_association.select().where(
            models.test_test_set_association.c.test_set_id == db_test_set.id
        )
    ).first()[0]
    result = models.TestResult(
        test_run_id=db_test_run.id,
        test_id=test_id,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        test_output=reply("stored").dumped(),
    )
    test_db.add(result)
    test_db.flush()
    return result


def _user(run):
    user = MagicMock()
    user.organization_id = run.organization_id
    user.id = run.user_id
    return user


@patch(_PLAN_MODELS, return_value={})
@patch(_DISPATCH, return_value=MagicMock(id="task-1"))
class TestRescoreATestRun:
    def test_a_new_run_records_the_run_it_judges(
        self, _dispatch, _plan, test_db, db_test_run, db_source_result
    ):
        picks = [{"id": str(uuid.uuid4()), "name": "Accuracy"}]
        judge = uuid.uuid4()
        db_test_run.run_config = {"tests_tagged": ["smoke"], "execution_mode": "Sequential"}

        task, run = rescore_test_run(
            test_db, _user(db_test_run), db_test_run, metrics=picks, evaluation_model_id=judge
        )

        assert task.id == "task-1"
        assert run.run_config == {
            "metrics": picks,
            "metrics_source": "execution_time",
            "evaluation_model_id": str(judge),
            "rescore": {"source_run_id": str(db_test_run.id)},
            "tests_tagged": ["smoke"],
        }
        assert (run.test_set_id, run.endpoint_id) == (
            db_test_run.test_set_id,
            db_test_run.endpoint_id,
        )
        assert run.attributes["total_tests"] == 1

    def test_a_run_without_results_is_refused(self, _dispatch, _plan, test_db, db_test_run):
        with pytest.raises(InvalidRescore, match="no results"):
            rescore_test_run(test_db, _user(db_test_run), db_test_run)

    def test_the_route_answers_with_both_runs(
        self, _dispatch, _plan, authenticated_client, db_test_run, db_source_result
    ):
        response = authenticated_client.post(f"/test_runs/{db_test_run.id}/rescore", json={})

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["source_run_id"] == str(db_test_run.id)
        assert body["test_run_id"] != str(db_test_run.id)

    def test_a_re_score_names_the_run_it_judged(
        self, _dispatch, _plan, authenticated_client, db_test_run, db_source_result
    ):
        started = authenticated_client.post(f"/test_runs/{db_test_run.id}/rescore", json={})
        rescore_id = started.json()["test_run_id"]
        expected = {"id": str(db_test_run.id), "name": db_test_run.name}

        detail = authenticated_client.get(f"/test_runs/{rescore_id}")
        listed = authenticated_client.get("/test_runs/", params={"limit": 100})
        source = authenticated_client.get(f"/test_runs/{db_test_run.id}")

        assert detail.json()["rescore_source"] == expected
        by_id = {run["id"]: run for run in listed.json()}
        assert by_id[rescore_id]["rescore_source"] == expected
        assert by_id[str(db_test_run.id)]["rescore_source"] is None
        assert source.json()["rescore_source"] is None


def test_execute_refuses_the_old_reuse_field(authenticated_client, db_test_set, db_endpoint):
    response = authenticated_client.post(
        f"/test_sets/{db_test_set.id}/execute/{db_endpoint.id}",
        json={"reference_test_run_id": str(uuid.uuid4())},
    )

    assert response.status_code == 422
    assert "rescore" in response.text


# ---------------------------------------------------------------------------
# Tests: get_last_completed_test_run
# ---------------------------------------------------------------------------


class TestGetLastCompletedTestRun:
    """Tests for the last-run lookup service."""

    def test_returns_latest_run(
        self,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_test_set,
        db_endpoint,
        db_test_run,
        db_test_results,
    ):
        """Returns summary of the latest test run."""
        result = get_last_completed_test_run(
            db=test_db,
            test_set_identifier=str(db_test_set.id),
            endpoint_id=db_endpoint.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result is not None
        assert result["id"] == str(db_test_run.id)
        assert result["nano_id"] == db_test_run.nano_id
        assert result["name"] == db_test_run.name
        assert result["test_count"] == 3
        # 2 passed out of 3 = 66.7%
        assert result["pass_rate"] == 66.7

    def test_returns_none_when_no_runs(
        self,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_test_set,
        db_endpoint,
    ):
        """Returns None when no test runs exist for the combo."""
        result = get_last_completed_test_run(
            db=test_db,
            test_set_identifier=str(db_test_set.id),
            endpoint_id=db_endpoint.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result is None

    def test_returns_none_for_unknown_test_set(
        self,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_endpoint,
    ):
        """Returns None when the test set does not exist."""
        result = get_last_completed_test_run(
            db=test_db,
            test_set_identifier=str(uuid.uuid4()),
            endpoint_id=db_endpoint.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result is None


# ---------------------------------------------------------------------------
# Tests: last-run endpoint via TestClient
# ---------------------------------------------------------------------------


class TestLastRunEndpoint:
    """Integration tests for GET /test_sets/{id}/last-run/{endpoint_id}."""

    def test_last_run_exists(
        self,
        authenticated_client,
        db_test_set,
        db_endpoint,
        db_test_run,
        db_test_results,
    ):
        """Endpoint returns 200 with run summary."""
        response = authenticated_client.get(
            f"/test_sets/{db_test_set.id}/last-run/{db_endpoint.id}"
        )
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == str(db_test_run.id)
        assert data["nano_id"] == db_test_run.nano_id
        assert data["name"] == db_test_run.name
        assert data["test_count"] == 3
        assert data["pass_rate"] == 66.7

    def test_last_run_not_found(
        self,
        authenticated_client,
        db_test_set,
        db_endpoint,
    ):
        """Endpoint returns 404 when no runs exist."""
        response = authenticated_client.get(
            f"/test_sets/{db_test_set.id}/last-run/{db_endpoint.id}"
        )
        assert response.status_code == 404
