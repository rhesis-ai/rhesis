"""The execute and re-score routes check only the models the run uses (issue #2853).

The check used to be a route dependency, so it ran before the request was read and
asked for the evaluation and execution models whatever the run contained. It now runs
once the run's metrics are resolved.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestType
from rhesis.backend.app.utils.crud_utils import get_or_create_type_lookup
from rhesis.backend.app.utils.model_errors import MODEL_NOT_CONFIGURED, ModelConfigurationError

_RESOLVE = "rhesis.backend.app.utils.user_model_utils.resolve_model"
_OWN_MODEL_BROKEN = ModelConfigurationError("API key not found for provider 'openai'")


# The shapes a test takes, by its columns.
_SHAPES = {
    "one_turn": {"turns": [{"input": "Hi"}]},
    "simulated": {"turns": [], "simulate": True, "goal": "Book a flight"},
    "scripted": {"turns": [{"input": "Hi"}, {"input": "Book a flight"}]},
}


def _test_set_with_metric(test_db, organization, user, db_status, backend, shape="one_turn"):
    """A test set holding one test of *shape*, scored by one metric of *backend*."""
    multi_turn = shape != "one_turn"
    org_id, user_id = organization.id, user.id
    test_type = get_or_create_type_lookup(
        test_db,
        "TestType",
        (TestType.MULTI_TURN if multi_turn else TestType.SINGLE_TURN).value,
        str(org_id),
        str(user_id),
    )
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
        test_type_id=test_type.id,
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
                test_output={"output": "ok"},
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
def multi_turn_sdk_target(test_db, test_organization, db_user, db_status, db_endpoint, db_test_run):
    test_set = _test_set_with_metric(
        test_db, test_organization, db_user, db_status, "sdk", shape="simulated"
    )
    return _target(test_db, db_test_run, test_set, db_endpoint)


@pytest.fixture
def scripted_sdk_target(test_db, test_organization, db_user, db_status, db_endpoint, db_test_run):
    test_set = _test_set_with_metric(
        test_db, test_organization, db_user, db_status, "sdk", shape="scripted"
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
        assert run.attributes["metric_plan"]["has_multi_turn"] is False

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
        """No multi-turn test, so a broken execution model is not this run's problem."""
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

    def test_multi_turn_run_still_asks_for_both_models(
        self, authenticated_client: TestClient, multi_turn_sdk_target
    ):
        """Even with SDK metrics only: Penelope runs the conversation and the goal is judged."""
        with (
            patch(_RESOLVE, return_value=MagicMock()) as resolve,
            patch(
                "rhesis.backend.jobs.launch_job",
                return_value=MagicMock(id="task-1"),
            ),
        ):
            response = _execute(authenticated_client, multi_turn_sdk_target)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [c.args[2] for c in resolve.call_args_list] == ["evaluation", "execution"]

    def test_plan_records_that_a_test_simulates(
        self, authenticated_client: TestClient, test_db, multi_turn_sdk_target
    ):
        with (
            patch(_RESOLVE, return_value=MagicMock()),
            patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="task-1")),
        ):
            response = _execute(authenticated_client, multi_turn_sdk_target)

        plan = test_db.get(models.TestRun, response.json()["test_run_id"]).attributes["metric_plan"]
        assert (plan["has_multi_turn"], plan["has_simulated"]) == (True, True)

    def test_scripted_conversation_asks_only_for_the_evaluation_model(
        self, authenticated_client: TestClient, test_db, scripted_sdk_target
    ):
        """It is judged as a conversation, but nothing drives it: no Penelope."""
        with (
            patch(_RESOLVE, return_value=MagicMock()) as resolve,
            patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="task-1")),
        ):
            response = _execute(authenticated_client, scripted_sdk_target)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [c.args[2] for c in resolve.call_args_list] == ["evaluation"]
        plan = test_db.get(models.TestRun, response.json()["test_run_id"]).attributes["metric_plan"]
        assert (plan["has_multi_turn"], plan["has_simulated"]) == (True, False)

    def test_multi_turn_run_is_refused_when_the_execution_model_is_broken(
        self, authenticated_client: TestClient, multi_turn_sdk_target
    ):
        def _resolve(_db, _user, purpose, override=None):
            if purpose == "execution":
                raise ValueError("RHESIS_API_KEY is not set")
            return MagicMock()

        with (
            patch(_RESOLVE, side_effect=_resolve),
            patch("rhesis.backend.jobs.launch_job") as launch,
        ):
            response = _execute(authenticated_client, multi_turn_sdk_target)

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

    def test_multi_turn_rescore_asks_for_the_evaluation_model_only(
        self, authenticated_client: TestClient, multi_turn_sdk_target, db_test_run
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


def _single_turn_test(test_db, organization, user, db_status, backend):
    """A single-turn test whose requirement carries one metric of *backend*."""
    org_id, user_id = organization.id, user.id
    backend_type = get_or_create_type_lookup(
        test_db, "BackendType", backend, str(org_id), str(user_id)
    )
    metric_type = get_or_create_type_lookup(
        test_db, "MetricType", "custom-prompt", str(org_id), str(user_id)
    )
    test_type = get_or_create_type_lookup(
        test_db, "TestType", TestType.SINGLE_TURN.value, str(org_id), str(user_id)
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
    prompt = models.Prompt(
        content="What is 2+2?",
        expected_response="4",
        language_code="en",
        organization_id=org_id,
        user_id=user_id,
        status_id=db_status.id,
    )
    test_db.add_all([metric, requirement, prompt])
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
        test_type_id=test_type.id,
        prompt_id=prompt.id,
        turns=[{"input": prompt.content, "expect": {"response": prompt.expected_response}}],
        requirement_id=requirement.id,
    )
    test_db.add(test)
    test_db.commit()
    return test


class TestExecuteSingleTest:
    """``POST /tests/execute`` runs one test in place, under the same rule."""

    def _execute(self, client, test, endpoint, evaluate_metrics=True):
        with patch("rhesis.backend.app.services.test_execution.TestRunner") as runner_class:
            runner_class.return_value.run = AsyncMock(return_value=(1.0, {"output": "4"}, {}))
            response = client.post(
                "/tests/execute",
                json={
                    "test_id": str(test.id),
                    "endpoint_id": str(endpoint.id),
                    "evaluate_metrics": evaluate_metrics,
                },
            )
        return response, runner_class.return_value.run

    def test_sdk_only_test_runs_without_an_evaluation_model(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        db_user,
        db_status,
        db_endpoint,
    ):
        test = _single_turn_test(test_db, test_organization, db_user, db_status, "sdk")

        with patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN) as resolve:
            response, run = self._execute(authenticated_client, test, db_endpoint)

        assert response.status_code == status.HTTP_200_OK, response.text
        resolve.assert_not_called()
        assert run.call_args.kwargs["evaluation_model"] is None

    def test_llm_metric_is_refused_when_the_evaluation_model_is_broken(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        db_user,
        db_status,
        db_endpoint,
    ):
        test = _single_turn_test(test_db, test_organization, db_user, db_status, "rhesis")

        with patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN):
            response, run = self._execute(authenticated_client, test, db_endpoint)

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        assert response.json()["detail"]["error_code"] == MODEL_NOT_CONFIGURED
        run.assert_not_called()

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
        test = _single_turn_test(test_db, test_organization, db_user, db_status, "rhesis")

        with patch(_RESOLVE, side_effect=_OWN_MODEL_BROKEN) as resolve:
            response, run = self._execute(
                authenticated_client, test, db_endpoint, evaluate_metrics=False
            )

        assert response.status_code == status.HTTP_200_OK, response.text
        resolve.assert_not_called()
        assert run.call_args.kwargs["evaluate_metrics"] is False


class TestExecuteSingleMultiTurnTest:
    """A multi-turn test run in place needs both models, whatever its metrics are."""

    @pytest.fixture
    def multi_turn_test(self, test_db, test_organization, db_user, db_status):
        test_type = get_or_create_type_lookup(
            test_db,
            "TestType",
            TestType.MULTI_TURN.value,
            str(test_organization.id),
            str(db_user.id),
        )
        test = models.Test(
            user_id=db_user.id,
            organization_id=test_organization.id,
            test_type_id=test_type.id,
            **_SHAPES["simulated"],
        )
        test_db.add(test)
        test_db.commit()
        return test

    def _execute(self, client, test, endpoint):
        with patch("rhesis.backend.app.services.test_execution.TestRunner") as runner_class:
            runner_class.return_value.run = AsyncMock(return_value=(1.0, {"turns": 1}, {}))
            response = client.post(
                "/tests/execute",
                json={"test_id": str(test.id), "endpoint_id": str(endpoint.id)},
            )
        return response, runner_class.return_value.run

    def test_builds_both_models(
        self, authenticated_client: TestClient, multi_turn_test, db_endpoint
    ):
        with patch(_RESOLVE, side_effect=lambda _db, _user, purpose, override=None: purpose):
            response, run = self._execute(authenticated_client, multi_turn_test, db_endpoint)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert run.call_args.kwargs["evaluation_model"] == "evaluation"
        assert run.call_args.kwargs["execution_model"] == "execution"

    def test_is_refused_when_the_execution_model_cannot_be_built(
        self, authenticated_client: TestClient, multi_turn_test, db_endpoint
    ):
        def _resolve(_db, _user, purpose, override=None):
            if purpose == "execution":
                raise ValueError("RHESIS_API_KEY is not set")
            return MagicMock()

        with patch(_RESOLVE, side_effect=_resolve):
            response, run = self._execute(authenticated_client, multi_turn_test, db_endpoint)

        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.text
        detail = response.json()["detail"]
        assert detail["error_code"] == MODEL_NOT_CONFIGURED
        assert "DEFAULT_EXECUTION_MODEL" in detail["deployment_hint"]
        run.assert_not_called()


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
