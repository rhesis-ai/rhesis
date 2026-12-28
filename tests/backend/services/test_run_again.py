"""Run a test run, or a batch, again: the settings the new runs get, and the routes.

Runs are prepared and queued without models, experiments or a broker: ``start_run``,
``prepare_run`` and ``dispatch_runs`` are stood in for, so what is checked is what they
are handed.
"""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.schemas.test_run import ParameterVersions
from rhesis.backend.app.services.run_again import (
    NothingToRunAgain,
    failed_test_ids,
    run_again,
    run_again_config,
    run_batch_again,
)
from tests.backend.fixtures.test_setup import create_test_organization_and_user
from tests.backend.routes.test_test_run_detail_test_set_deleted import (
    _auth,
    _make_run_with_test_set,
)

MODULE = "rhesis.backend.app.services.run_again"
LAUNCH = "rhesis.backend.app.services.test_run_launch"
EXPERIMENT = str(uuid.uuid4())
RESOLVED = {
    "parameters": {"model": "gpt-4o"},
    "parameter_version": "v2",
    "parameter_experiment_id": EXPERIMENT,
    "parameter_source": "environment",
    "parameter_source_environment": "production",
    "parameter_experiment_name": "Greenfield",
}


def _results(db: Session, run: models.TestRun, outcomes, *, in_set: bool = True) -> list:
    """One test and result per (execution, verdict); returns the test ids."""
    test_ids = []
    for execution, verdict in outcomes:
        test = models.Test(
            messages=[{"role": "user", "content": "Hi"}],
            organization_id=run.organization_id,
            user_id=run.user_id,
        )
        db.add(test)
        db.flush()
        if in_set:
            db.execute(
                models.test_test_set_association.insert().values(
                    test_id=test.id,
                    test_set_id=run.test_set_id,
                    organization_id=run.organization_id,
                    user_id=run.user_id,
                )
            )
        db.add(
            models.TestResult(
                organization_id=run.organization_id,
                user_id=run.user_id,
                test_run_id=run.id,
                test_id=test.id,
                execution=execution,
                verdict=verdict,
            )
        )
        test_ids.append(str(test.id))
    db.flush()
    return test_ids


@pytest.fixture
def owner(test_db):
    label = uuid.uuid4().hex[:8]
    return create_test_organization_and_user(
        test_db, f"Run Again Org {label}", f"owner@run-again-{label}.com", "Owner"
    )


@pytest.fixture
def run(test_db, owner):
    org, user, _ = owner
    test_run, _ = _make_run_with_test_set(test_db, org, user)
    return test_run


class TestFailedTests:
    def test_failed_and_errored_only(self, test_db, run):
        passed, failed, errored, cancelled = _results(
            test_db,
            run,
            [("ok", "pass"), ("ok", "fail"), ("error", None), ("cancelled", None)],
        )
        assert failed_test_ids(test_db, run.id) == sorted([failed, errored])


class TestSettings:
    def test_copies_the_settings_without_what_was_resolved(self, test_db, run):
        run.run_config = {"execution_mode": "Parallel", **RESOLVED}
        assert run_again_config(
            test_db, run, failures_only=False, versions=ParameterVersions.RUN
        ) == {
            "execution_mode": "Parallel",
            "parameters_ref": {"experiment_id": EXPERIMENT, "version": "v2"},
        }

    def test_current_versions_resolve_afresh(self, test_db, run):
        ref = {"experiment_id": EXPERIMENT, "environment": "production", "version": "v2"}
        run.run_config = {"parameters_ref": ref, **RESOLVED}
        config = run_again_config(
            test_db, run, failures_only=False, versions=ParameterVersions.CURRENT
        )
        assert config["parameters_ref"] == {
            "experiment_id": EXPERIMENT,
            "environment": "production",
        }

    def test_a_run_without_an_experiment_gets_no_ref(self, test_db, run):
        run.run_config = {"execution_mode": "Sequential"}
        config = run_again_config(test_db, run, failures_only=False, versions=ParameterVersions.RUN)
        assert config == {"execution_mode": "Sequential"}

    def test_failures_only_keeps_those_tests(self, test_db, run):
        _, failed = _results(test_db, run, [("ok", "pass"), ("ok", "fail")])
        config = run_again_config(test_db, run, failures_only=True, versions=ParameterVersions.RUN)
        assert config["only_test_ids"] == [failed]

    def test_failed_tests_that_left_the_set_are_nothing(self, test_db, run):
        _results(test_db, run, [("ok", "fail")], in_set=False)
        assert (
            run_again_config(test_db, run, failures_only=True, versions=ParameterVersions.RUN)
            is None
        )

    def test_failures_only_without_failures_is_nothing(self, test_db, run):
        _results(test_db, run, [("ok", "pass")])
        assert (
            run_again_config(test_db, run, failures_only=True, versions=ParameterVersions.RUN)
            is None
        )


class TestRunAgain:
    def test_starts_a_run_with_the_settings(self, test_db, owner, run):
        _, user, _ = owner
        run.run_config = {"execution_mode": "Parallel"}
        new_run = SimpleNamespace(id=uuid.uuid4(), name="again")
        with patch(f"{MODULE}.start_run", return_value=(MagicMock(id="task"), new_run)) as start:
            out = run_again(test_db, user, run)

        assert out == {"test_run_id": new_run.id, "test_run_name": "again", "task_id": "task"}
        assert start.call_args.kwargs["endpoint_id"] == run.endpoint_id
        assert start.call_args.kwargs["run_config"] == {"execution_mode": "Parallel"}

    def test_a_deleted_test_set_is_refused(self, test_db, owner, run):
        _, user, _ = owner
        run.test_set.deleted_at = datetime.now(timezone.utc)
        with pytest.raises(NothingToRunAgain, match="deleted"):
            run_again(test_db, user, run)

    def test_a_rescore_judges_the_same_runs_traces_again(self, test_db, owner, run):
        _, user, _ = owner
        source, _ = _make_run_with_test_set(test_db, *owner[:2])
        _results(test_db, source, [("ok", "pass")])
        picks = [{"id": str(uuid.uuid4()), "name": "Accuracy"}]
        judge = str(uuid.uuid4())
        run.run_config = {
            "metrics": picks,
            "evaluation_model_id": judge,
            "evaluation_model_name": "gpt",
            "rescore": {"source_run_id": str(source.id)},
        }
        new_run = SimpleNamespace(id=uuid.uuid4(), name="again")
        with (
            patch(f"{LAUNCH}.start_run", return_value=(MagicMock(id="task"), new_run)) as start,
            patch("rhesis.backend.app.services.test_set.enforce_test_execution_quota"),
        ):
            out = run_again(test_db, user, run, failures_only=True)

        assert out["test_run_id"] == new_run.id
        config = start.call_args.kwargs["run_config"]
        assert config["rescore"] == {"source_run_id": str(source.id)}
        assert (config["metrics"], config["evaluation_model_id"]) == (picks, judge)
        assert start.call_args.kwargs["test_set"].id == source.test_set_id

    def test_a_window_rescore_judges_the_same_window(self, test_db, owner, run):
        _, user, _ = owner
        window = {"environment": "production", "to": "2026-12-01T00:00:00Z", "limit": 500}
        picks = [{"id": str(uuid.uuid4()), "name": "Tone"}]
        run.run_config = {
            "metrics": picks,
            "evaluation_model_id": "judge-1",
            "rescore": {"window": window},
        }
        with patch(
            f"{LAUNCH}.start_run",
            return_value=(MagicMock(id="task"), SimpleNamespace(id=1, name="w")),
        ) as start:
            run_again(test_db, user, run)

        kwargs = start.call_args.kwargs
        assert kwargs["run_config"]["rescore"]["window"]["to"].startswith("2026-12-01")
        assert kwargs["run_config"]["metrics"] == picks
        assert kwargs["run_config"]["evaluation_model_id"] == "judge-1"
        assert (kwargs["test_set"], kwargs["project_id"]) == (None, run.project_id)

    def test_a_rescore_of_a_deleted_run_is_refused(self, test_db, owner, run):
        _, user, _ = owner
        run.run_config = {"rescore": {"source_run_id": str(uuid.uuid4())}}
        with pytest.raises(NothingToRunAgain, match="deleted"):
            run_again(test_db, user, run)

    def test_a_run_without_its_endpoint_is_refused(self, test_db, owner, run):
        _, user, _ = owner
        run.endpoint_id = None
        with pytest.raises(NothingToRunAgain):
            run_again(test_db, user, run)


def _prepared(db, user, **run):
    return SimpleNamespace(id=uuid.uuid4(), name=f"again-{run['test_set'].id.hex[:4]}"), "task"


@pytest.fixture
def launch():
    with (
        patch(f"{LAUNCH}.prepare_run", side_effect=_prepared) as prepare,
        patch(f"{LAUNCH}.dispatch_runs") as dispatch,
        patch("rhesis.backend.app.services.test_set.enforce_test_execution_quota"),
        patch(f"{MODULE}.enforce_job_capacity") as capacity,
    ):
        yield SimpleNamespace(prepare=prepare, dispatch=dispatch, capacity=capacity)


class TestBatchAgain:
    def test_a_new_batch_with_each_runs_settings(self, test_db, owner, run, launch):
        _, user, _ = owner
        run.run_config = {"execution_mode": "Parallel"}
        run.attributes = {"batch_id": "old", "batch_name": "old-name"}

        out = run_batch_again(test_db, user, [run, run])

        assert out["batch_id"] != "old"
        attributes = [c.kwargs["attributes"] for c in launch.prepare.call_args_list]
        (name,) = {a.pop("batch_name") for a in attributes}
        assert name and name != "old-name"
        assert attributes == [
            {"batch_id": out["batch_id"], "batch_size": 2, "batch_index": i} for i in range(2)
        ]
        launch.capacity.assert_called_once()
        assert launch.capacity.call_args.kwargs["slots"] == 2
        assert len(out["members"]) == 2

    @pytest.fixture
    def tagged(self, test_db, run):
        """The run as a batch of the tag "nightly"; its set lost the tag, another carries it."""
        owner = {"organization_id": run.organization_id, "user_id": run.user_id}
        run.attributes = {"batch_id": "old", "batch_set_tag": "nightly"}
        run.run_config = {"execution_mode": "Sequential", "metrics": [{"id": "m", "name": "M"}]}
        now, empty = (
            models.TestSet(name=name, project_id=run.test_set.project_id, **owner)
            for name in ("Now", "Empty")
        )
        test = models.Test(messages=[{"role": "user", "content": "Hi"}], **owner)
        tag = models.Tag(name="nightly", **owner)
        test_db.add_all([now, empty, test, tag])
        test_db.flush()
        for test_set in (now, empty):
            test_db.add(
                models.TaggedItem(
                    tag_id=tag.id, entity_id=test_set.id, entity_type="TestSet", **owner
                )
            )
        test_db.execute(
            models.test_test_set_association.insert().values(
                test_id=test.id, test_set_id=now.id, **owner
            )
        )
        test_db.flush()
        return now

    def test_a_batch_of_a_tag_runs_the_sets_carrying_it_now(
        self, test_db, owner, run, launch, tagged
    ):
        _, user, _ = owner

        run_batch_again(test_db, user, [run])

        (call,) = launch.prepare.call_args_list
        assert call.kwargs["test_set"].id == tagged.id
        assert call.kwargs["run_config"]["execution_mode"] == "Sequential"
        assert call.kwargs["run_config"]["metrics"] == [{"id": "m", "name": "M"}]
        assert call.kwargs["attributes"]["batch_set_tag"] == "nightly"
        assert [s["test_set"] for s in call.kwargs["attributes"]["batch_skipped"]] == ["Empty"]

    def test_failures_of_a_tag_batch_run_in_the_sets_they_failed_in(
        self, test_db, owner, run, launch, tagged
    ):
        _, user, _ = owner
        failed = _results(test_db, run, [("ok", "fail")])

        run_batch_again(test_db, user, [run], failures_only=True)

        (call,) = launch.prepare.call_args_list
        assert call.kwargs["test_set"].id == run.test_set_id
        assert call.kwargs["run_config"]["only_test_ids"] == failed

    def test_failures_only_leaves_out_runs_without_failures(self, test_db, owner, run, launch):
        _, user, _ = owner
        clean = models.TestRun(
            name="clean",
            organization_id=run.organization_id,
            user_id=run.user_id,
            status_id=run.status_id,
            endpoint_id=run.endpoint_id,
            test_set_id=run.test_set_id,
        )
        test_db.add(clean)
        test_db.flush()
        failed = _results(test_db, run, [("ok", "fail")])
        _results(test_db, clean, [("ok", "pass")])

        out = run_batch_again(test_db, user, [run, clean], failures_only=True)

        assert len(out["members"]) == 1
        assert launch.prepare.call_args.kwargs["run_config"]["only_test_ids"] == failed

    def test_a_batch_holding_a_rescore_is_refused(self, test_db, owner, run, launch):
        _, user, _ = owner
        run.run_config = {"rescore": {"source_run_id": str(uuid.uuid4())}}
        with pytest.raises(NothingToRunAgain, match="re-score"):
            run_batch_again(test_db, user, [run])

    def test_nothing_failed_anywhere_is_refused(self, test_db, owner, run, launch):
        _, user, _ = owner
        with pytest.raises(NothingToRunAgain):
            run_batch_again(test_db, user, [run], failures_only=True)
        launch.prepare.assert_not_called()


class TestRoutes:
    def test_an_unknown_run_is_not_found(self, client: TestClient, owner):
        _, _, token = owner
        response = client.post(f"/test_runs/{uuid.uuid4()}/run-again", headers=_auth(token))
        assert response.status_code == 404

    def test_nothing_to_run_again_is_unprocessable(self, client: TestClient, owner, run):
        _, _, token = owner
        response = client.post(
            f"/test_runs/{run.id}/run-again", json={"failures_only": True}, headers=_auth(token)
        )
        assert response.status_code == 422
        assert "failed or errored" in response.json()["detail"]

    def test_starts_the_run(self, client: TestClient, owner, run):
        _, _, token = owner
        new_run = SimpleNamespace(id=uuid.uuid4(), name="again")
        with patch(f"{MODULE}.start_run", return_value=(MagicMock(id="task"), new_run)) as start:
            response = client.post(
                f"/test_runs/{run.id}/run-again",
                json={"parameter_versions": "current"},
                headers=_auth(token),
            )

        assert response.status_code == 200, response.text
        assert response.json()["test_run_id"] == str(new_run.id)
        start.assert_called_once()

    def test_an_unknown_batch_is_not_found(self, client: TestClient, owner):
        _, _, token = owner
        response = client.post(f"/test_runs/batches/{uuid.uuid4()}/run-again", headers=_auth(token))
        assert response.status_code == 404


def test_starts_the_batch_again(client: TestClient, test_db, owner, run):
    _, _, token = owner
    batch_id = uuid.uuid4()
    run.attributes = {"batch_id": str(batch_id), "batch_index": 0}
    test_db.commit()
    new_run = SimpleNamespace(id=uuid.uuid4(), name="again")
    with (
        patch(f"{MODULE}.launch_runs", return_value=[new_run]) as launch,
        patch(f"{MODULE}.enforce_job_capacity"),
    ):
        response = client.post(f"/test_runs/batches/{batch_id}/run-again", headers=_auth(token))

    assert response.status_code == 200, response.text
    body = response.json()
    assert [m["test_run_id"] for m in body["members"]] == [str(new_run.id)]
    assert launch.call_args.args[2][0]["attributes"]["batch_id"] == body["batch_id"]
