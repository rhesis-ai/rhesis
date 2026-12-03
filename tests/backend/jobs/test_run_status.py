"""
Tests for test run status management.

Verifies:
1. RunStatus enum includes Queued status
2. create_test_run defaults to Queued status
3. create_test_run copies the draft's endpoint, test set and run_config onto the run
4. update_test_run_status handles Queued -> Progress transition
"""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

from rhesis.backend.jobs.enums import RunStatus
from rhesis.backend.jobs.execution.run import create_test_run, update_test_run_status


class TestRunStatusEnum:
    """Test RunStatus enum values."""

    def test_queued_status_exists(self):
        assert RunStatus.QUEUED.value == "Queued"

    def test_progress_status_exists(self):
        assert RunStatus.PROGRESS.value == "Progress"

    def test_all_statuses_present(self):
        expected = {"Queued", "Progress", "Completed", "Partial", "Failed", "Cancelled"}
        actual = {s.value for s in RunStatus}
        assert actual == expected


def _draft(test_count=5, **run_config):
    """A run not yet created, the way draft_run builds one."""
    from rhesis.backend.app.models.test_run import TestRun

    return TestRun(
        organization_id=uuid4(),
        user_id=uuid4(),
        endpoint_id=uuid4(),
        test_set_id=uuid4(),
        run_config=run_config,
    )


@contextmanager
def _create_patches(test_count=5):
    """Patch create_test_run's collaborators; yields (get_status, schemas, crud)."""
    with (
        patch("rhesis.backend.jobs.execution.run.schemas") as mock_schemas,
        patch("rhesis.backend.jobs.execution.run.test_run_crud") as mock_crud,
        patch("rhesis.backend.jobs.execution.run.get_or_create_status") as mock_get_status,
        patch("rhesis.backend.app.services.test_set.count_run_tests", return_value=test_count),
        patch("rhesis.backend.app.services.version_info.apply_version_snapshot_to_run_attributes"),
        patch(
            "rhesis.backend.app.services.experiment.apply_parameter_snapshot_to_run_attributes",
            side_effect=lambda session, **kw: SimpleNamespace(
                attributes=kw["attributes"], experiment_id=None
            ),
        ),
    ):
        mock_get_status.return_value = Mock(id=uuid4())
        mock_schemas.TestRunCreate = MagicMock()
        yield mock_get_status, mock_schemas, mock_crud


class TestCreateTestRun:
    """Test create_test_run function."""

    def test_created_queued(self):
        draft = _draft()
        session = MagicMock()
        with _create_patches() as (mock_get_status, mock_schemas, _):
            create_test_run(session, draft)

        mock_get_status.assert_called_once_with(
            session, "Queued", "TestRun", organization_id=str(draft.organization_id)
        )
        attributes = mock_schemas.TestRunCreate.call_args.kwargs["attributes"]
        assert attributes["task_state"] == "Queued"
        assert "started_at" not in attributes

    def test_run_carries_endpoint_set_and_its_own_settings(self):
        draft = _draft(execution_mode="Sequential")
        with _create_patches() as (_, mock_schemas, _crud):
            create_test_run(MagicMock(), draft)

        kwargs = mock_schemas.TestRunCreate.call_args.kwargs
        assert kwargs["endpoint_id"] == draft.endpoint_id
        assert kwargs["test_set_id"] == draft.test_set_id
        assert kwargs["run_config"] == {"execution_mode": "Sequential"}

    def test_task_id_optional(self):
        with _create_patches() as (_, mock_schemas, mock_crud):
            result = create_test_run(MagicMock(), _draft())

        assert result == mock_crud.create_test_run.return_value
        assert "task_id" not in mock_schemas.TestRunCreate.call_args.kwargs["attributes"]

    def test_task_id_recorded(self):
        with _create_patches() as (_, mock_schemas, _crud):
            create_test_run(MagicMock(), _draft(), task_id="task-1")

        assert mock_schemas.TestRunCreate.call_args.kwargs["attributes"]["task_id"] == "task-1"

    def test_total_tests_stored_in_attributes(self):
        with _create_patches(test_count=12) as (_, mock_schemas, _crud):
            create_test_run(MagicMock(), _draft())

        assert mock_schemas.TestRunCreate.call_args.kwargs["attributes"]["total_tests"] == 12


class TestUpdateTestRunStatus:
    """Test update_test_run_status with Queued status."""

    @patch("rhesis.backend.jobs.execution.run.schemas")
    @patch("rhesis.backend.jobs.execution.run.test_run_crud")
    @patch("rhesis.backend.jobs.execution.run.get_or_create_status")
    def test_queued_to_progress_transition(self, mock_get_status, mock_crud, mock_schemas):
        """Test transitioning a test run from Queued to Progress."""
        mock_status = Mock()
        mock_status.id = uuid4()
        mock_get_status.return_value = mock_status

        mock_test_run = Mock()
        mock_test_run.id = uuid4()
        mock_test_run.organization_id = uuid4()
        mock_test_run.user_id = uuid4()
        mock_test_run.attributes = {"task_state": "Queued"}

        mock_schemas.TestRunUpdate = MagicMock()

        session = MagicMock()
        update_test_run_status(session, mock_test_run, RunStatus.PROGRESS.value)

        assert mock_test_run.attributes["task_state"] == "Progress"
        assert mock_test_run.attributes["status"] == "Progress"
        assert "completed_at" not in mock_test_run.attributes

    @patch("rhesis.backend.jobs.execution.run.schemas")
    @patch("rhesis.backend.jobs.execution.run.test_run_crud")
    @patch("rhesis.backend.jobs.execution.run.get_or_create_status")
    def test_queued_status_no_completed_at(self, mock_get_status, mock_crud, mock_schemas):
        """Setting status to Queued should not add completed_at."""
        mock_status = Mock()
        mock_status.id = uuid4()
        mock_get_status.return_value = mock_status

        mock_test_run = Mock()
        mock_test_run.id = uuid4()
        mock_test_run.organization_id = uuid4()
        mock_test_run.user_id = uuid4()
        mock_test_run.attributes = {}

        mock_schemas.TestRunUpdate = MagicMock()

        session = MagicMock()
        update_test_run_status(session, mock_test_run, RunStatus.QUEUED.value)

        assert mock_test_run.attributes["task_state"] == "Queued"
        assert "completed_at" not in mock_test_run.attributes
