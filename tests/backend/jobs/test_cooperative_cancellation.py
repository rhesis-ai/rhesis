"""Cooperative cancellation for background jobs.

Cancelling a job or test run only ever calls Celery's revoke() -- there is no
separate "stop now" signal. On a thread pool, revoke() without terminate=True
cannot interrupt work already dispatched to a pool thread. The job has to stop itself:
either it waits for the revoke (jobs/revocation.py), or it checks the worker's
in-process revoke set at a safe point.

A runner waits for it while its tests run, in both execution modes, and records the run's
terminal status: nothing else does, since task_revoked only fires for a task that
had not started yet (see BaseJob's docstring on JobStatus.CANCELLING).
"""

import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from celery.worker import state
from celery.worker.control import Panel

from rhesis.backend.jobs.enums import ExecutionMode, RunStatus
from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.execution.batch.invocation import TestOutput
from rhesis.backend.jobs.execution.shared import is_task_revoked
from rhesis.backend.jobs.revocation import revoked_event

BATCH = "rhesis.backend.jobs.execution.batch"


def revoke(*task_ids):
    """What a worker does when the control message arrives."""
    return Panel.data["revoke"](SimpleNamespace(), list(task_ids))


@pytest.fixture(autouse=True)
def no_leftover_revokes():
    yield
    state.revoked.clear()


class TestRevokedEvent:
    def test_a_revoke_from_another_thread_wakes_the_job_at_once(self):
        """Worker control messages arrive on the consumer's thread."""

        async def waited():
            with revoked_event("task-1") as revoked:
                threading.Timer(0.05, revoke, ["other", "task-1"]).start()
                started = time.monotonic()
                await asyncio.wait_for(revoked.wait(), 5)
                return time.monotonic() - started

        assert asyncio.run(waited()) < 0.5

    def test_one_that_came_before_the_job_waited(self):
        revoke("task-1")

        async def is_set():
            with revoked_event("task-1") as revoked:
                return revoked.is_set()

        assert asyncio.run(is_set())

    def test_a_task_delivered_twice_wakes_in_both_places(self):
        async def both():
            with revoked_event("task-1") as first:
                with revoked_event("task-1") as second:
                    with revoked_event("task-1"):
                        pass
                    revoke("task-1")
                    await asyncio.sleep(0)
                    return first.is_set(), second.is_set()

        assert asyncio.run(both()) == (True, True)

    def test_another_jobs_revoke_is_ignored(self):
        async def is_set():
            with revoked_event("task-1") as revoked:
                revoke("task-2")
                await asyncio.sleep(0)
                return revoked.is_set()

        assert not asyncio.run(is_set())

    def test_celery_still_records_it_and_replies(self):
        """Also once the job is over and nothing waits for it."""

        async def over():
            with revoked_event("task-1"):
                pass

        asyncio.run(over())
        assert "ok" in revoke("task-1")
        assert is_task_revoked("task-1")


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
    """The batch path's own write of the terminal status.

    Nothing else does this for a batch stopped mid-flight: the test-run-cancel
    endpoint sets Cancelled eagerly for the case it drives itself, but a job
    cancelled while its batch is already running has no other writer.
    """

    def test_marks_the_test_run_cancelled(self):
        from rhesis.backend.jobs.execution.batch import _mark_test_run_cancelled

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
        from rhesis.backend.jobs.execution.batch import _mark_test_run_cancelled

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
        from rhesis.backend.jobs.execution.batch import _mark_test_run_cancelled

        ctx = MagicMock(organization_id="org-1", user_id="user-1", project_id=None)
        ctx.test_run.id = "run-1"

        with patch(
            "rhesis.backend.app.database.get_db_with_tenant_variables",
            side_effect=RuntimeError("db gone"),
        ):
            _mark_test_run_cancelled(ctx)  # must not raise


class TestBatchSkipsCollectionOnCancellation:
    """execute_tests_as_batch: any cancelled result marks the run cancelled, and
    collect_results is skipped when no test finished; an empty batch does neither."""

    def _run(self, results, tests=None):
        from rhesis.backend.jobs.execution.batch import execute_tests_as_batch

        session = MagicMock()
        test_config = MagicMock()
        test_run = MagicMock()
        test_run.attributes = {"task_id": "task-1"}
        tests = tests if tests is not None else [MagicMock(id="t1"), MagicMock(id="t2")]

        ctx = MagicMock(
            organization_id="org-1",
            user_id="user-1",
            project_id=None,
            batch_concurrency=1,
            per_test_timeout=30,
            test_data={str(t.id): {} for t in tests},
        )
        ctx.test_run = test_run

        with (
            patch(
                "rhesis.backend.jobs.execution.batch.prefetch_execution_context",
                return_value=ctx,
            ),
            patch("rhesis.backend.jobs.execution.shared.update_test_run_start"),
            patch("rhesis.backend.jobs.execution.batch.run_batch", return_value=MagicMock()),
            patch("rhesis.backend.jobs.execution.batch.run_on_thread_loop", return_value=results),
            patch("rhesis.backend.jobs.execution.batch._persist_failed_results"),
            patch("rhesis.backend.jobs.execution.batch._mark_test_run_cancelled") as mock_mark,
            patch(
                "rhesis.backend.jobs.execution.shared.trigger_results_collection"
            ) as mock_trigger,
        ):
            result = execute_tests_as_batch(session, test_config, test_run, tests)

        return result, mock_mark, mock_trigger

    def test_all_cancelled_marks_run_cancelled_and_skips_collection(self):
        results = [
            {"test_id": "t1", "status": "cancelled", "execution_time": 0},
            {"test_id": "t2", "status": "cancelled", "execution_time": 0},
        ]

        result, mock_mark, mock_trigger = self._run(results)

        mock_mark.assert_called_once()
        mock_trigger.assert_not_called()
        assert result["status"] == "cancelled"

    def test_a_run_stopped_partway_is_cancelled_and_keeps_its_results(self):
        results = [
            {"test_id": "t1", "status": "succeeded", "execution_time": 10},
            {"test_id": "t2", "status": "cancelled", "execution_time": 0},
        ]

        result, mock_mark, mock_trigger = self._run(results)

        mock_mark.assert_called_once()
        mock_trigger.assert_called_once()
        assert result["status"] == "cancelled"

    def test_empty_batch_skips_collection_without_marking_cancelled(self):
        """An empty batch is not a cancellation -- there is nothing to mark."""
        result, mock_mark, mock_trigger = self._run([], tests=[])

        mock_mark.assert_not_called()
        mock_trigger.assert_not_called()
        assert "status" not in result


class TestSequentialCancellation:
    """A sequential run stops inside the endpoint call it is waiting for, and starts no other."""

    def _run(self, get_output):
        from rhesis.backend.jobs.execution.batch import execute_tests_as_batch

        test_run = MagicMock(attributes={"task_id": "task-1"})
        tests = [MagicMock(id=f"t{i}") for i in range(1, 4)]
        ctx = ExecutionContext(
            test_config=MagicMock(),
            test_run=test_run,
            test_set=MagicMock(),
            endpoint=MagicMock(),
            organization_id="org-1",
            user_id="user-1",
            test_data={
                t.id: {"test": t, "prompt_content": "prompt", "expected_response": ""}
                for t in tests
            },
            tests_with_files=set(),
        )
        with (
            patch(f"{BATCH}.prefetch_execution_context", return_value=ctx),
            patch("rhesis.backend.jobs.execution.shared.update_test_run_start"),
            patch(f"{BATCH}.runner.get_output", side_effect=get_output),
            patch(f"{BATCH}.runner._save_result") as save,
            patch(f"{BATCH}._mark_test_run_cancelled") as mark,
            patch("rhesis.backend.jobs.execution.shared.trigger_results_collection") as trigger,
        ):
            result = execute_tests_as_batch(
                MagicMock(),
                MagicMock(attributes={}),
                test_run,
                tests,
                execution_mode=ExecutionMode.SEQUENTIAL,
            )
        return result, [c.args[1] for c in save.call_args_list], mark, trigger

    def test_a_revoke_stops_the_call_in_flight_and_starts_no_other(self):
        started, interrupted = [], []

        async def _second_hangs(ctx, test, test_id, *args):
            started.append(test_id)
            if test_id == "t2":
                revoke("task-1")
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    interrupted.append(test_id)
                    raise
            return TestOutput(response={"output": "fine"})

        result, saved, mark, trigger = self._run(_second_hangs)

        assert started == ["t1", "t2"]
        assert interrupted == ["t2"]
        assert saved == ["t1"]
        mark.assert_called_once()
        trigger.assert_called_once()
        assert [r["status"] for r in trigger.call_args.args[2]] == [
            "succeeded",
            "cancelled",
            "cancelled",
        ]
        assert result["status"] == "cancelled"
        assert result["total_tests"] == 3

    def test_a_run_revoked_before_it_starts_runs_no_test(self):
        revoke("task-1")
        result, saved, _mark, trigger = self._run(lambda *args: pytest.fail("a test started"))

        assert saved == []
        trigger.assert_not_called()
        assert result["status"] == "cancelled"

    def test_no_revoke_runs_to_completion(self):
        result, saved, mark, trigger = self._run(
            lambda *args: TestOutput(response={"output": "fine"})
        )

        assert saved == ["t1", "t2", "t3"]
        mark.assert_not_called()
        trigger.assert_called_once()
        assert "status" not in result
        assert result["execution_mode"] == ExecutionMode.SEQUENTIAL.value
