"""Cooperative cancellation for background jobs.

Cancelling a job or test run only ever calls Celery's revoke() -- there is no
separate "stop now" signal. On a thread pool, revoke() without terminate=True
cannot interrupt work already dispatched to a pool thread; it only marks the
task id in the worker's in-process revoke set. So a job stops only if it is
checking that set itself at a safe point.

The engine's watchdog polls it inside the async loop, in either execution mode, and the
engine writes the run's terminal status when a cancellation happens mid-flight -- nothing
else does, since task_revoked only fires for a task that had not started yet (see
BaseJob's docstring on JobStatus.CANCELLING).
"""

from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.enums import RunStatus
from rhesis.backend.jobs.execution.shared import is_task_revoked


class TestIsTaskRevoked:
    def test_false_without_a_task_id(self):
        assert is_task_revoked(None) is False
        assert is_task_revoked("") is False

    def test_true_when_in_the_revoke_set(self):
        with patch("celery.worker.state.revoked", {"task-1"}):
            assert is_task_revoked("task-1") is True

    def test_false_when_not_in_the_revoke_set(self):
        with patch("celery.worker.state.revoked", {"some-other-task"}):
            assert is_task_revoked("task-1") is False

    def test_false_outside_a_worker(self):
        """No worker state module importable -- must not raise."""
        with patch.dict("sys.modules", {"celery.worker.state": None}):
            assert is_task_revoked("task-1") is False


class TestMarkTestRunCancelled:
    """The engine's own write of the terminal status.

    Nothing else does this for a run stopped mid-flight: the test-run-cancel
    endpoint sets Cancelled eagerly for the case it drives itself, but a job
    cancelled while its plays are already running has no other writer.
    """

    def test_marks_the_test_run_cancelled(self):
        from rhesis.backend.jobs.execution.engine import _mark_test_run_cancelled

        ctx = MagicMock(organization_id="org-1", user_id="user-1", project_id=None)
        ctx.test_run.id = "run-1"

        fake_db = MagicMock()
        fake_test_run = MagicMock()
        fake_db.query.return_value.filter.return_value.first.return_value = fake_test_run

        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables") as mock_get_db,
            patch("rhesis.backend.jobs.execution.run.update_test_run_status") as mock_update_status,
        ):
            mock_get_db.return_value.__enter__.return_value = fake_db

            _mark_test_run_cancelled(ctx)

        mock_update_status.assert_called_once_with(
            fake_db, fake_test_run, RunStatus.CANCELLED.value
        )
        fake_db.commit.assert_called_once()

    def test_missing_test_run_is_a_no_op(self):
        """The run may have been hard-deleted between dispatch and cancellation."""
        from rhesis.backend.jobs.execution.engine import _mark_test_run_cancelled

        ctx = MagicMock(organization_id="org-1", user_id="user-1", project_id=None)
        ctx.test_run.id = "run-1"

        fake_db = MagicMock()
        fake_db.query.return_value.filter.return_value.first.return_value = None

        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables") as mock_get_db,
            patch("rhesis.backend.jobs.execution.run.update_test_run_status") as mock_update_status,
        ):
            mock_get_db.return_value.__enter__.return_value = fake_db

            _mark_test_run_cancelled(ctx)

        mock_update_status.assert_not_called()

    def test_failure_does_not_propagate(self):
        """Best-effort, like every other job-tracking write."""
        from rhesis.backend.jobs.execution.engine import _mark_test_run_cancelled

        ctx = MagicMock(organization_id="org-1", user_id="user-1", project_id=None)
        ctx.test_run.id = "run-1"

        with patch(
            "rhesis.backend.app.database.get_db_with_tenant_variables",
            side_effect=RuntimeError("db gone"),
        ):
            _mark_test_run_cancelled(ctx)  # must not raise


class TestCancelledRunIsStillCollected:
    """run_plays: a revoked run is marked cancelled first, then collected like any other, so
    its finished tests still get stats, usage and the schedule's outcome."""

    def _run(self, results, tests=None, cancelled=False, revoked=False):
        from rhesis.backend.jobs.execution.engine import run_plays

        session = MagicMock()
        test_run = MagicMock()
        test_run.attributes = {"task_id": "task-1"}
        test_run.run_config = {}
        tests = tests if tests is not None else [MagicMock(id="t1"), MagicMock(id="t2")]

        ctx = MagicMock(
            organization_id="org-1",
            user_id="user-1",
            project_id=None,
            batch_concurrency=1,
            per_test_timeout=30,
            test_data={str(t.id): {} for t in tests},
            deadline_exceeded=False,
            cancelled=cancelled,
        )
        ctx.test_run = test_run

        engine = "rhesis.backend.jobs.execution.engine"
        with (
            patch(f"{engine}.prefetch_execution_context", return_value=ctx),
            patch(f"{engine}.update_test_run_start"),
            patch(f"{engine}.run_loop", new=MagicMock()),
            patch(f"{engine}.run_on_thread_loop", return_value=results),
            patch(f"{engine}.is_task_revoked", return_value=revoked),
            patch(f"{engine}._persist_failed_results"),
            patch(f"{engine}._mark_test_run_cancelled") as mock_mark,
            patch(f"{engine}.trigger_results_collection") as mock_trigger,
        ):
            result = run_plays(session, test_run, tests)

        return result, mock_mark, mock_trigger

    def test_a_revoke_the_watchdog_saw_marks_the_run_cancelled(self):
        results = [
            {"test_id": "t1", "status": "succeeded", "execution_time": 10},
            {"test_id": "t2", "status": "cancelled", "execution_time": 0},
        ]

        result, mock_mark, mock_trigger = self._run(results, cancelled=True)

        mock_mark.assert_called_once()
        mock_trigger.assert_called_once()
        assert result["status"] == "cancelled"

    def test_a_revoke_after_the_last_play_leaves_a_complete_run(self):
        results = [{"test_id": "t1", "status": "succeeded", "execution_time": 10}]

        result, mock_mark, mock_trigger = self._run(results, revoked=True)

        mock_mark.assert_not_called()
        mock_trigger.assert_called_once()
        assert result.get("status") != "cancelled"

    def test_a_revoke_that_stopped_a_play_cancels_the_run(self):
        results = [
            {"test_id": "t1", "status": "succeeded", "execution_time": 10},
            {"test_id": "t2", "status": "cancelled", "execution_time": 0},
        ]

        result, mock_mark, mock_trigger = self._run(results, revoked=True)

        mock_mark.assert_called_once()
        mock_trigger.assert_called_once()
        assert result["status"] == "cancelled"

    def test_no_revoke_collects_the_results(self):
        results = [
            {"test_id": "t1", "status": "succeeded", "execution_time": 10},
            {"test_id": "t2", "status": "failed", "execution_time": 0},
        ]

        result, mock_mark, mock_trigger = self._run(results)

        mock_mark.assert_not_called()
        mock_trigger.assert_called_once()
        assert "status" not in result

    def test_empty_run_skips_collection_without_marking_cancelled(self):
        """An empty run is not a cancellation -- there is nothing to mark."""
        result, mock_mark, mock_trigger = self._run([], tests=[])

        mock_mark.assert_not_called()
        mock_trigger.assert_not_called()
        assert "status" not in result


@pytest.mark.unit
class TestCollectingACancelledRun:
    def test_counts_its_tests_and_keeps_it_cancelled(self):
        from datetime import datetime, timezone

        from rhesis.backend.jobs.execution.result_processor import TestRunProcessor

        test_run = MagicMock()
        test_run.status.name = "Cancelled"
        processor = "rhesis.backend.jobs.execution.result_processor"
        with (
            patch(f"{processor}.get_test_statistics", return_value=(3, 2, 1, 0, 1)),
            patch(f"{processor}.get_test_context", return_value=("set", "ep", "ep-id", "proj")),
            patch(f"{processor}.calculate_execution_time", return_value="1m"),
            patch(f"{processor}.update_test_run_status") as update,
        ):
            summary = TestRunProcessor(MagicMock()).process_test_run_results(
                MagicMock(), test_run, "run-1", datetime.now(timezone.utc)
            )

        assert update.call_args.args[2] == "Cancelled"
        assert (summary["tests_passed"], summary["tests_failed"]) == (2, 1)
        assert summary["execution_status"] == "Cancelled"
