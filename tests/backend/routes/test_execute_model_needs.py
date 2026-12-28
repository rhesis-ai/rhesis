"""The execute and re-score routes check only the models the run uses (issue #2853).

The check used to be a route dependency, so it ran before the request was read and
asked for the evaluation and execution models whatever the run contained. It now runs
once the run's metrics are resolved.
"""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app import models
from rhesis.backend.app.utils.crud_utils import get_or_create_type_lookup
from rhesis.backend.app.utils.model_errors import MODEL_NOT_CONFIGURED, ModelConfigurationError
from tests.backend.fixtures.outputs import reply

_RESOLVE = "rhesis.backend.app.utils.user_model_utils.resolve_model"
_OWN_MODEL_BROKEN = ModelConfigurationError("API key not found for provider 'openai'")


# The shapes a test takes, by its columns.
_SHAPES = {
    "one_message": {"messages": [{"role": "user", "content": "Hi"}]},
    "simulated": {"messages": [], "simulate": True, "goal": "Book a flight"},
    "written": {
        "messages": [
            {"role": "user", "content": "Hi"},
            {"role": "user", "content": "Book a flight"},
        ]
    },
}


def _test_set_with_metric(test_db, organization, user, db_status, backend, shape="one_message"):
    """A test set holding one test of *shape*, scored by one metric of *backend*."""
    org_id, user_id = organization.id, user.id
    backend_type = get_or_create_type_lookup(
        test_db, "BackendType", backend, str(org_id), str(user_id)
    )
    metric_type = get_or_create_type_lookup(
        test_db, "MetricType", "custom-prompt", str(org_id), str(user_id)
    )
    metric = models.Metric(
        name=f"{backend} metric",
        class_name="NumericJudge",
        score_type="numeric",
        evaluation_prompt="Evaluate",
        backend_type_id=backend_type.id,
        metric_type_id=metric_type.id,
        organization_id=org_id,
        user_id=user_id,
    )
    test_set = models.TestSet(
        name=f"{backend}-metric-test-set",
        user_id=user_id,
        organization_id=org_id,
        status_id=db_status.id,
    )
    test = models.Test(
        user_id=user_id,
        organization_id=org_id,
        **_SHAPES[shape],
    )
    test_db.add_all([metric, test_set, test])
    test_db.flush()
    test_db.execute(
        models.test_set_metric_association.insert().values(
            test_set_id=test_set.id, metric_id=metric.id, organization_id=org_id, user_id=user_id
        )
    )
    test_db.execute(
        models.test_test_set_association.insert().values(
            test_id=test.id, test_set_id=test_set.id, organization_id=org_id, user_id=user_id
        )
    )
    return test_set


def _target(test_db, db_test_run, test_set, endpoint):
    """The set and endpoint to execute, with ``db_test_run`` made a run of them to re-score."""
    db_test_run.test_set_id = test_set.id
    db_test_run.endpoint_id = endpoint.id
    for (test_id,) in test_db.query(models.test_test_set_association.c.test_id).filter(
        models.test_test_set_association.c.test_set_id == test_set.id
    ):
        test_db.add(
            models.TestResult(
                test_run_id=db_test_run.id,
                test_id=test_id,
                organization_id=db_test_run.organization_id,
                user_id=db_test_run.user_id,
                test_output=reply("ok").dumped(),
            )
        )
    test_db.commit()
    return SimpleNamespace(test_set_id=test_set.id, endpoint_id=endpoint.id)


@pytest.fixture
def sdk_only_target(test_db, test_organization, db_user, db_status, db_endpoint, db_test_run):
    test_set = _test_set_with_metric(test_db, test_organization, db_user, db_status, "sdk")
    return _target(test_db, db_test_run, test_set, db_endpoint)


@pytest.fixture
def llm_metric_target(test_db, test_organization, db_user, db_status, db_endpoint, db_test_run):
    test_set = _test_set_with_metric(test_db, test_organization, db_user, db_status, "rhesis")
    return _target(test_db, db_test_run, test_set, db_endpoint)


@pytest.fixture
def conversation_sdk_target(
    test_db, test_organization, db_user, db_status, db_endpoint, db_test_run
):
    test_set = _test_set_with_metric(
        test_db, test_organization, db_user, db_status, "sdk", shape="simulated"
    )
    return _target(test_db, db_test_run, test_set, db_endpoint)


@pytest.fixture
def written_sdk_target(test_db, test_organization, db_user, db_status, db_endpoint, db_test_run):
    test_set = _test_set_with_metric(
        test_db, test_organization, db_user, db_status, "sdk", shape="written"
    )
    return _target(test_db, db_test_run, test_set, db_endpoint)


def _run_count(test_db, test_set_id):
    return test_db.query(models.TestRun).filter(models.TestRun.test_set_id == test_set_id).count()


def _execute(client, target):
    return client.post(f"/test_sets/{target.test_set_id}/execute/{target.endpoint_id}")


class TestExecuteTestSet:
    def test_sdk_only_run_starts_without_an_evaluation_model(
        self, authenticated_client: TestClient, test_db, sdk_only_target
    ):
        with (
            patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN) as resolve,
            patch(
                "rhesis.backend.jobs.launch_job",
                return_value=MagicMock(id="task-1"),
            ) as launch,
        ):
            response = _execute(authenticated_client, sdk_only_target)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["status"] == "submitted"
        resolve.assert_not_called()
        launch.assert_called_once()

        run = test_db.get(models.TestRun, response.json()["test_run_id"])
        assert run.attributes["metric_plan"]["metric_backends"] == ["sdk"]
        assert run.attributes["metric_plan"]["has_simulated"] is False

    def test_llm_metric_is_refused_when_the_orgs_evaluation_model_is_broken(
        self, authenticated_client: TestClient, test_db, llm_metric_target
    ):
        before = _run_count(test_db, llm_metric_target.test_set_id)
        with (
            patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN),
            patch("rhesis.backend.jobs.launch_job") as launch,
        ):
            response = _execute(authenticated_client, llm_metric_target)

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        detail = response.json()["detail"]
        assert detail["error_code"] == MODEL_NOT_CONFIGURED
        assert "api key" in detail["message"].lower()
        assert "deployment_hint" not in detail
        launch.assert_not_called()
        assert _run_count(test_db, llm_metric_target.test_set_id) == before

    def test_llm_metric_is_refused_when_the_deployment_default_cannot_be_built(
        self, authenticated_client: TestClient, llm_metric_target
    ):
        """The #2681 split: the deployment's own default is a 500, with a hint."""
        with (
            patch(_RESOLVE, side_effect=ValueError("RHESIS_API_KEY is not set")),
            patch("rhesis.backend.jobs.launch_job") as launch,
        ):
            response = _execute(authenticated_client, llm_metric_target)

        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.text
        detail = response.json()["detail"]
        assert detail["error_code"] == MODEL_NOT_CONFIGURED
        assert "DEFAULT_EVALUATION_MODEL" in detail["deployment_hint"]
        assert "RHESIS_API_KEY" not in response.text
        launch.assert_not_called()

    def test_llm_metric_only_asks_for_the_evaluation_model(
        self, authenticated_client: TestClient, llm_metric_target
    ):
        """No conversation, so a broken execution model is not this run's problem."""
        with (
            patch(_RESOLVE, return_value=MagicMock()) as resolve,
            patch(
                "rhesis.backend.jobs.launch_job",
                return_value=MagicMock(id="task-1"),
            ),
        ):
            response = _execute(authenticated_client, llm_metric_target)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [c.args[2] for c in resolve.call_args_list] == ["evaluation"]

    def test_conversation_run_still_asks_for_both_models(
        self, authenticated_client: TestClient, conversation_sdk_target
    ):
        """Even with SDK metrics only: Penelope runs the conversation and the goal is judged."""
        with (
            patch(_RESOLVE, return_value=MagicMock()) as resolve,
            patch(
                "rhesis.backend.jobs.launch_job",
                return_value=MagicMock(id="task-1"),
            ),
        ):
            response = _execute(authenticated_client, conversation_sdk_target)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [c.args[2] for c in resolve.call_args_list] == ["evaluation", "execution"]

    def test_plan_records_that_a_test_simulates(
        self, authenticated_client: TestClient, test_db, conversation_sdk_target
    ):
        with (
            patch(_RESOLVE, return_value=MagicMock()),
            patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="task-1")),
        ):
            response = _execute(authenticated_client, conversation_sdk_target)

        plan = test_db.get(models.TestRun, response.json()["test_run_id"]).attributes["metric_plan"]
        assert plan["has_simulated"] is True

    def test_written_conversation_with_sdk_metrics_asks_for_no_model(
        self, authenticated_client: TestClient, test_db, written_sdk_target
    ):
        """Nothing drives it, and its metrics, not its shape, decide whether it needs a judge."""
        with (
            patch(_RESOLVE, return_value=MagicMock()) as resolve,
            patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="task-1")),
        ):
            response = _execute(authenticated_client, written_sdk_target)

        assert response.status_code == status.HTTP_200_OK, response.text
        resolve.assert_not_called()
        plan = test_db.get(models.TestRun, response.json()["test_run_id"]).attributes["metric_plan"]
        assert plan["has_simulated"] is False

    def test_conversation_run_is_refused_when_the_execution_model_is_broken(
        self, authenticated_client: TestClient, conversation_sdk_target
    ):
        def _resolve(_db, _user, purpose, override=None):
            if purpose == "execution":
                raise ValueError("RHESIS_API_KEY is not set")
            return MagicMock()

        with (
            patch(_RESOLVE, side_effect=_resolve),
            patch("rhesis.backend.jobs.launch_job") as launch,
        ):
            response = _execute(authenticated_client, conversation_sdk_target)

        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.text
        assert "DEFAULT_EXECUTION_MODEL" in response.json()["detail"]["deployment_hint"]
        launch.assert_not_called()


class TestRescore:
    """Re-score had no model check at all."""

    def test_llm_metric_is_refused_when_the_evaluation_model_is_broken(
        self, authenticated_client: TestClient, llm_metric_target, db_test_run
    ):
        assert db_test_run.test_set_id == llm_metric_target.test_set_id

        with (
            patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN),
            patch("rhesis.backend.jobs.launch_job") as launch,
        ):
            response = authenticated_client.post(f"/test_runs/{db_test_run.id}/rescore")

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        detail = response.json()["detail"]
        assert detail["error_code"] == MODEL_NOT_CONFIGURED
        assert "re-score this test run" in detail["message"]
        launch.assert_not_called()

    def test_deployment_default_that_cannot_be_built_is_a_500(
        self, authenticated_client: TestClient, llm_metric_target, db_test_run
    ):
        with (
            patch(_RESOLVE, side_effect=ValueError("RHESIS_API_KEY is not set")),
            patch("rhesis.backend.jobs.launch_job") as launch,
        ):
            response = authenticated_client.post(f"/test_runs/{db_test_run.id}/rescore")

        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.text
        assert response.json()["detail"]["error_code"] == MODEL_NOT_CONFIGURED
        launch.assert_not_called()

    def test_checks_the_evaluation_model_the_rescore_names(
        self, authenticated_client: TestClient, llm_metric_target, db_test_run
    ):
        model_id = str(uuid.uuid4())
        with (
            patch(_RESOLVE, return_value=MagicMock()) as resolve,
            patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="task-1")),
        ):
            response = authenticated_client.post(
                f"/test_runs/{db_test_run.id}/rescore", json={"evaluation_model_id": model_id}
            )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [(c.args[2], c.kwargs["override"]) for c in resolve.call_args_list] == [
            ("evaluation", model_id)
        ]

    def test_conversation_rescore_asks_for_the_evaluation_model_only(
        self, authenticated_client: TestClient, conversation_sdk_target, db_test_run
    ):
        """A re-score replays the stored conversation, so Penelope never starts."""
        with (
            patch(_RESOLVE, return_value=MagicMock()) as resolve,
            patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="task-1")),
        ):
            response = authenticated_client.post(f"/test_runs/{db_test_run.id}/rescore")

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [c.args[2] for c in resolve.call_args_list] == ["evaluation"]

    def test_sdk_only_rescore_starts_without_an_evaluation_model(
        self, authenticated_client: TestClient, sdk_only_target, db_test_run
    ):
        with (
            patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN) as resolve,
            patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="task-1")),
        ):
            response = authenticated_client.post(f"/test_runs/{db_test_run.id}/rescore")

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["source_run_id"] == str(db_test_run.id)
        resolve.assert_not_called()


def _one_message_test(test_db, organization, user, db_status, backend):
    """A one-message test whose requirement carries one metric of *backend*."""
    org_id, user_id = organization.id, user.id
    backend_type = get_or_create_type_lookup(
        test_db, "BackendType", backend, str(org_id), str(user_id)
    )
    metric_type = get_or_create_type_lookup(
        test_db, "MetricType", "custom-prompt", str(org_id), str(user_id)
    )
    metric = models.Metric(
        name=f"{backend} requirement metric",
        class_name="NumericJudge",
        score_type="numeric",
        evaluation_prompt="Evaluate",
        backend_type_id=backend_type.id,
        metric_type_id=metric_type.id,
        organization_id=org_id,
        user_id=user_id,
    )
    requirement = models.Requirement(
        name=f"{backend} requirement", organization_id=org_id, user_id=user_id
    )
    test_db.add_all([metric, requirement])
    test_db.flush()
    test_db.execute(
        models.requirement_metric_association.insert().values(
            requirement_id=requirement.id,
            metric_id=metric.id,
            organization_id=org_id,
            user_id=user_id,
        )
    )
    test = models.Test(
        user_id=user_id,
        organization_id=org_id,
        messages=[{"role": "user", "content": "What is 2+2?"}],
        expect_data={"replies": [{"response": "4"}]},
        requirement_id=requirement.id,
    )
    test_db.add(test)
    test_db.commit()
    return test


@contextmanager
def _in_place(output):
    """The in-place play's conversation and judge stubbed; yields them."""
    from rhesis.backend.app.services import test_execution
    from rhesis.backend.jobs.execution.conversation import Conversation

    converse = AsyncMock(return_value=Conversation(output=reply(output)))
    judge = AsyncMock(return_value={})
    with (
        patch.object(test_execution, "get_endpoint", return_value=MagicMock()),
        patch.object(test_execution, "_converse", converse),
        patch.object(test_execution, "_judge", judge),
    ):
        # _converse(db, test, endpoint, org, user, execution_model, evaluation_model)
        yield SimpleNamespace(
            converse=converse,
            judge=judge,
            models=lambda: (converse.call_args.args[6], converse.call_args.args[5]),
        )


class TestExecuteSingleTest:
    """``POST /tests/execute`` runs one test in place, under the same rule."""

    def _execute(self, client, test, endpoint, evaluate_metrics=True):
        with _in_place("4") as play:
            response = client.post(
                "/tests/execute",
                json={
                    "test_id": str(test.id),
                    "endpoint_id": str(endpoint.id),
                    "evaluate_metrics": evaluate_metrics,
                },
            )
        return response, play

    def test_sdk_only_test_runs_without_an_evaluation_model(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        db_user,
        db_status,
        db_endpoint,
    ):
        test = _one_message_test(test_db, test_organization, db_user, db_status, "sdk")

        with patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN) as resolve:
            response, run = self._execute(authenticated_client, test, db_endpoint)

        assert response.status_code == status.HTTP_200_OK, response.text
        resolve.assert_not_called()
        assert run.models() == (None, None)

    def test_llm_metric_is_refused_when_the_evaluation_model_is_broken(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        db_user,
        db_status,
        db_endpoint,
    ):
        test = _one_message_test(test_db, test_organization, db_user, db_status, "rhesis")

        with patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN):
            response, run = self._execute(authenticated_client, test, db_endpoint)

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        assert response.json()["detail"]["error_code"] == MODEL_NOT_CONFIGURED
        run.converse.assert_not_called()

    def test_without_metric_evaluation_no_model_is_needed(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        db_user,
        db_status,
        db_endpoint,
    ):
        """``evaluate_metrics=false`` judges nothing, whatever metrics the test has."""
        test = _one_message_test(test_db, test_organization, db_user, db_status, "rhesis")

        with patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN) as resolve:
            response, run = self._execute(
                authenticated_client, test, db_endpoint, evaluate_metrics=False
            )

        assert response.status_code == status.HTTP_200_OK, response.text
        resolve.assert_not_called()
        run.judge.assert_not_called()


class TestExecuteSingleSimulatedTest:
    """A simulated test run in place needs both models, whatever its metrics are."""

    @pytest.fixture
    def simulated_test(self, test_db, test_organization, db_user, db_status):
        test = models.Test(
            user_id=db_user.id,
            organization_id=test_organization.id,
            **_SHAPES["simulated"],
        )
        test_db.add(test)
        test_db.commit()
        return test

    def _execute(self, client, test, endpoint):
        with _in_place("Hello") as play:
            response = client.post(
                "/tests/execute",
                json={"test_id": str(test.id), "endpoint_id": str(endpoint.id)},
            )
        return response, play

    def test_builds_both_models(
        self, authenticated_client: TestClient, simulated_test, db_endpoint
    ):
        with patch(_RESOLVE, side_effect=lambda _db, _user, purpose, override=None: purpose):
            response, run = self._execute(authenticated_client, simulated_test, db_endpoint)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert run.models() == ("evaluation", "execution")

    def test_is_refused_when_the_execution_model_cannot_be_built(
        self, authenticated_client: TestClient, simulated_test, db_endpoint
    ):
        def _resolve(_db, _user, purpose, override=None):
            if purpose == "execution":
                raise ValueError("RHESIS_API_KEY is not set")
            return MagicMock()

        with patch(_RESOLVE, side_effect=_resolve):
            response, run = self._execute(authenticated_client, simulated_test, db_endpoint)

        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.text
        detail = response.json()["detail"]
        assert detail["error_code"] == MODEL_NOT_CONFIGURED
        assert "DEFAULT_EXECUTION_MODEL" in detail["deployment_hint"]
        run.converse.assert_not_called()


class TestRefusedRunLeavesNoRun:
    """Execute and re-score resolve the run's metrics before the models can be checked."""

    def test_refused_execute(self, authenticated_client: TestClient, test_db, llm_metric_target):
        test_set_id = llm_metric_target.test_set_id
        before = _run_count(test_db, test_set_id)

        with (
            patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN),
            patch("rhesis.backend.jobs.launch_job"),
        ):
            response = authenticated_client.post(
                f"/test_sets/{test_set_id}/execute/{llm_metric_target.endpoint_id}"
            )

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        assert _run_count(test_db, test_set_id) == before

    def test_refused_rescore(
        self, authenticated_client: TestClient, test_db, llm_metric_target, db_test_run
    ):
        test_set_id = llm_metric_target.test_set_id
        before = _run_count(test_db, test_set_id)

        with (
            patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN),
            patch("rhesis.backend.jobs.launch_job"),
        ):
            response = authenticated_client.post(f"/test_runs/{db_test_run.id}/rescore")

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        assert _run_count(test_db, test_set_id) == before

    def test_accepted_execute_and_rescore_each_keep_theirs(
        self, authenticated_client: TestClient, test_db, sdk_only_target, db_test_run
    ):
        """The counterpart, so the two tests above cannot pass by counting nothing."""
        test_set_id = sdk_only_target.test_set_id
        before = _run_count(test_db, test_set_id)

        with patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="task-1")):
            executed = authenticated_client.post(
                f"/test_sets/{test_set_id}/execute/{sdk_only_target.endpoint_id}"
            )
            rescored = authenticated_client.post(f"/test_runs/{db_test_run.id}/rescore")

        assert executed.status_code == status.HTTP_200_OK, executed.text
        assert rescored.status_code == status.HTTP_200_OK, rescored.text
        assert _run_count(test_db, test_set_id) == before + 2

    def test_a_failure_while_creating_the_target_closes_the_savepoint(self, test_db):
        """So a caller that carries on is not left inside it."""
        from rhesis.backend.app.services import test_set as test_set_service

        db = MagicMock()
        with (
            patch.object(test_set_service, "plan_test_set_run", side_effect=RuntimeError("boom")),
        ):
            with pytest.raises(RuntimeError):
                test_set_service.execute_test_set_on_endpoint(
                    db=db,
                    test_set_identifier="set-1",
                    endpoint_id="endpoint-1",
                    current_user=MagicMock(),
                    metrics=[{"id": "m1", "name": "m"}],
                )

        db.begin_nested.return_value.rollback.assert_called_once()

    def test_refused_execute_when_the_caller_carries_on(self, test_db, db_user, llm_metric_target):
        """Onboarding catches the refusal and commits later, so a rollback of the
        whole request cannot be what removes the run."""
        from rhesis.backend.app.services.test_set import execute_test_set_on_endpoint
        from rhesis.backend.app.utils.model_errors import ModelNotConfiguredError

        test_set_id = llm_metric_target.test_set_id
        before = _run_count(test_db, test_set_id)

        with (
            patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN),
            patch("rhesis.backend.jobs.launch_job"),
        ):
            with pytest.raises(ModelNotConfiguredError):
                execute_test_set_on_endpoint(
                    db=test_db,
                    test_set_identifier=str(test_set_id),
                    endpoint_id=llm_metric_target.endpoint_id,
                    current_user=db_user,
                )
        test_db.commit()

        assert _run_count(test_db, test_set_id) == before

    def test_refused_rescore_when_the_caller_carries_on(
        self, test_db, db_user, llm_metric_target, db_test_run
    ):
        from rhesis.backend.app.services.rescore import rescore_test_run
        from rhesis.backend.app.utils.model_errors import ModelNotConfiguredError

        test_set_id = llm_metric_target.test_set_id
        before = _run_count(test_db, test_set_id)

        with (
            patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN),
            patch("rhesis.backend.jobs.launch_job"),
        ):
            with pytest.raises(ModelNotConfiguredError):
                rescore_test_run(test_db, db_user, db_test_run)
        test_db.commit()

        assert _run_count(test_db, test_set_id) == before
