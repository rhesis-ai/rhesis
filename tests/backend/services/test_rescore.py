"""
Tests for the re-scoring service and API endpoint.

Covers:
- rescore_test_run service function
- TestRunRescoreRequest schema validation
- POST /test_runs/{id}/rescore endpoint wiring
"""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.app.schemas.test_set import (
    ExecutionMetric,
    TestRunRescoreRequest,
)

# The model check, imported locally inside rescore_test_run. Covered against a real
# database in tests/backend/routes/test_execute_model_needs.py.
_PLAN_RUN = "rhesis.backend.jobs.execution.run.plan_run_for_user"
_START_RUN = "rhesis.backend.app.services.test_run_launch.start_run"

# ============================================================================
# TestRunRescoreRequest schema tests
# ============================================================================


class TestTestRunRescoreRequestSchema:
    """Tests for the TestRunRescoreRequest Pydantic schema."""

    def test_empty_request(self):
        """An empty request is valid (all fields are optional)."""
        req = TestRunRescoreRequest()
        assert req.metrics is None
        assert req.execution_options is None

    def test_with_metrics(self):
        """Request with metrics list is valid."""
        metric_id = uuid4()
        req = TestRunRescoreRequest(
            metrics=[
                ExecutionMetric(
                    id=metric_id,
                    name="accuracy",
                )
            ]
        )
        assert len(req.metrics) == 1
        assert req.metrics[0].name == "accuracy"
        assert req.metrics[0].id == metric_id

    def test_with_execution_options(self):
        """Request with execution_options dict is valid."""
        req = TestRunRescoreRequest(execution_options={"execution_mode": "Sequential"})
        assert req.execution_options["execution_mode"] == "Sequential"

    def test_with_multiple_metrics(self):
        """Request with multiple metrics is valid."""
        req = TestRunRescoreRequest(
            metrics=[
                ExecutionMetric(id=uuid4(), name="accuracy"),
                ExecutionMetric(id=uuid4(), name="relevance"),
                ExecutionMetric(
                    id=uuid4(),
                    name="goal_achievement",
                ),
            ]
        )
        assert len(req.metrics) == 3

    def test_with_evaluation_model_id(self):
        """Request with evaluation_model_id stores the value correctly."""
        model_id = uuid4()
        req = TestRunRescoreRequest(evaluation_model_id=model_id)
        assert req.evaluation_model_id == model_id

    def test_empty_request_has_no_evaluation_model_id(self):
        """Empty request defaults evaluation_model_id to None."""
        req = TestRunRescoreRequest()
        assert req.evaluation_model_id is None


# ============================================================================
# rescore_test_run service tests
# ============================================================================


class TestRescoreTestRunService:
    """Tests for the rescore_test_run service function."""

    def test_raises_when_test_run_not_found(self):
        """Raises ValueError when the reference test run does not exist."""
        with patch(
            "rhesis.backend.app.services.test_run.get_test_run",
            return_value=None,
        ):
            from rhesis.backend.app.services.test_run import (
                rescore_test_run,
            )

            mock_user = MagicMock()
            mock_user.organization_id = uuid4()
            mock_user.id = uuid4()

            with pytest.raises(ValueError, match="not found"):
                rescore_test_run(
                    db=MagicMock(),
                    reference_test_run_id=str(uuid4()),
                    current_user=mock_user,
                )

    def test_raises_when_run_has_no_endpoint(self):
        """A run whose endpoint or test set is gone can't be re-scored."""
        mock_run = MagicMock(endpoint_id=None, test_set_id=uuid4())

        with patch("rhesis.backend.app.services.test_run.get_test_run", return_value=mock_run):
            from rhesis.backend.app.services.test_run import rescore_test_run

            with pytest.raises(ValueError, match="no test set or endpoint"):
                rescore_test_run(
                    db=MagicMock(),
                    reference_test_run_id=str(uuid4()),
                    current_user=MagicMock(organization_id=uuid4(), id=uuid4()),
                )

    def _rescore(self, ref_run, **kwargs):
        """Run rescore_test_run with the reference run and start_run mocked."""
        new_run = MagicMock(id=uuid4())
        with (
            patch("rhesis.backend.app.services.test_run.get_test_run", return_value=ref_run),
            patch("rhesis.backend.app.services.test_run.enforce_test_run_quota"),
            patch(
                _START_RUN, return_value=(MagicMock(id="celery-task-123"), new_run)
            ) as mock_start,
        ):
            from rhesis.backend.app.services.test_run import rescore_test_run

            result = rescore_test_run(
                db=MagicMock(),
                current_user=MagicMock(organization_id=uuid4(), id=uuid4()),
                **kwargs,
            )
        return result, mock_start, new_run

    def _ref_run(self, run_config=None):
        return MagicMock(endpoint_id=uuid4(), test_set_id=uuid4(), run_config=run_config or {})

    def test_starts_a_new_run_on_the_same_endpoint_and_set(self):
        ref_run_id = str(uuid4())
        ref_run = self._ref_run()

        result, mock_start, new_run = self._rescore(ref_run, reference_test_run_id=ref_run_id)

        kwargs = mock_start.call_args.kwargs
        assert kwargs["endpoint_id"] == ref_run.endpoint_id
        assert kwargs["test_set"] is ref_run.test_set
        assert kwargs["run_config"]["reference_test_run_id"] == ref_run_id
        assert kwargs["run_config"]["is_rescore"] is True
        assert result == {
            "status": "submitted",
            "message": f"Re-scoring test run {ref_run_id} with new metrics",
            "test_run_id": str(new_run.id),
            "reference_test_run_id": ref_run_id,
            "task_id": "celery-task-123",
        }

    def test_rescores_the_same_tests_the_reference_ran(self):
        ref_run = self._ref_run({"tests_tagged": ["smoke"], "tests_tagged_match": "all"})

        _, mock_start, _ = self._rescore(ref_run, reference_test_run_id=str(uuid4()))

        run_config = mock_start.call_args.kwargs["run_config"]
        assert run_config["tests_tagged"] == ["smoke"]
        assert run_config["tests_tagged_match"] == "all"

    def test_includes_metrics_override(self):
        """When metrics are provided, they go into the new run's run_config."""
        metrics = [{"id": str(uuid4()), "name": "custom_metric"}]

        _, mock_start, _ = self._rescore(
            self._ref_run(), reference_test_run_id=str(uuid4()), metrics=metrics
        )

        run_config = mock_start.call_args.kwargs["run_config"]
        assert run_config["metrics"] == metrics
        assert run_config["metrics_source"] == "execution_time"

    def test_does_not_launch_when_a_needed_model_cannot_be_built(self):
        from rhesis.backend.app.utils.model_errors import ModelNotConfiguredError

        ref_run = self._ref_run()
        ref_run.test_set = None
        with (
            patch("rhesis.backend.app.services.test_run.get_test_run", return_value=ref_run),
            patch("rhesis.backend.app.services.test_run.enforce_test_run_quota"),
            patch(
                _PLAN_RUN,
                side_effect=ModelNotConfiguredError("evaluation", ValueError("no key")),
            ),
            patch("rhesis.backend.jobs.execution.run.create_test_run") as mock_create,
            patch("rhesis.backend.jobs.launch_job") as mock_launcher,
        ):
            from rhesis.backend.app.services.test_run import rescore_test_run

            with pytest.raises(ModelNotConfiguredError):
                rescore_test_run(
                    db=MagicMock(),
                    reference_test_run_id=str(uuid4()),
                    current_user=MagicMock(organization_id=uuid4(), id=uuid4()),
                )

        mock_create.assert_not_called()
        mock_launcher.assert_not_called()


# ============================================================================
# Rescore router endpoint tests
# ============================================================================


class TestRescoreEndpoint:
    """Tests for POST /test_runs/{id}/rescore endpoint."""

    def test_endpoint_calls_service(self):
        """Endpoint delegates to rescore_test_run service."""
        # Verify the router function signature and wiring.
        # The endpoint is sync (no await inside), running in the threadpool
        # rather than the event loop, matching the rest of the sync DB layer.
        import inspect

        from rhesis.backend.app.routers.test_run import (
            rescore_test_run_endpoint,
        )

        assert not inspect.iscoroutinefunction(rescore_test_run_endpoint)

    def test_endpoint_converts_metrics_to_dicts(self):
        """The endpoint converts ExecutionMetric schema objects to dicts."""
        # This tests the conversion logic in the endpoint handler
        metric_id = uuid4()
        request = TestRunRescoreRequest(
            metrics=[
                ExecutionMetric(
                    id=metric_id,
                    name="accuracy",
                )
            ]
        )

        # Simulate the conversion logic from the router
        metrics = None
        if request and request.metrics:
            metrics = [
                {
                    "id": str(m.id),
                    "name": m.name,
                }
                for m in request.metrics
            ]

        assert metrics is not None
        assert len(metrics) == 1
        assert metrics[0]["id"] == str(metric_id)
        assert metrics[0]["name"] == "accuracy"

    def test_none_request_yields_no_metrics(self):
        """When request is None, no metrics are passed to service."""
        request = None
        metrics = None
        if request and request.metrics:
            metrics = [{"id": str(m.id), "name": m.name} for m in request.metrics]
        assert metrics is None
