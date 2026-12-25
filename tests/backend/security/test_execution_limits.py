"""Server-side bounds on test-run execution.

Execution options (concurrency, retries, timeouts) arrive in a test configuration's
attributes, which any caller can set. They are clamped to JobLimitSettings, not refused.
A run also stops itself at EXECUTION_TIME_LIMIT, because the worker's thread pool
ignores Celery's own time limits and a run past the broker's visibility timeout would
be delivered to a second worker.
"""

import asyncio
import logging
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from rhesis.backend.app.config.settings import JobLimitSettings
from rhesis.backend.jobs.execution.engine.limits import (
    DEFAULT_BATCH_CONCURRENCY,
    DEFAULT_INVOKE_MAX_ATTEMPTS,
    DEFAULT_PER_TEST_TIMEOUT,
    DEFAULT_RECOVERY_ROUNDS,
    resolve_execution_options,
)


@pytest.fixture(autouse=True)
def _no_operator_overrides(monkeypatch):
    monkeypatch.delenv("BATCH_CONCURRENCY", raising=False)
    monkeypatch.delenv("RECOVERY_ROUNDS", raising=False)


class TestExecutionOptionsAreClamped:
    def test_oversized_options_are_clamped_to_the_server_maxima(self, caplog):
        limits = JobLimitSettings()
        attrs = {
            "batch_concurrency": 10_000,
            "per_test_timeout": 10**9,
            "invoke_max_attempts": 1_000,
            "invoke_retry_min_wait": 10**6,
            "invoke_retry_max_wait": 10**6,
            "recovery_rounds": 99,
        }

        with caplog.at_level(logging.WARNING):
            options = resolve_execution_options(attrs, "cfg-1")

        assert options["batch_concurrency"] == limits.max_batch_concurrency
        assert options["per_test_timeout"] == limits.max_per_test_timeout
        assert options["invoke_max_attempts"] == limits.max_invoke_attempts
        assert options["invoke_retry_min_wait"] == limits.max_invoke_retry_wait
        assert options["invoke_retry_max_wait"] == limits.max_invoke_retry_wait
        assert options["recovery_rounds"] == limits.max_recovery_rounds
        assert "batch_concurrency=10000 clamped" in caplog.text

    def test_defaults_are_untouched(self):
        options = resolve_execution_options({}, "cfg-1")

        assert options["batch_concurrency"] == DEFAULT_BATCH_CONCURRENCY
        assert options["per_test_timeout"] == DEFAULT_PER_TEST_TIMEOUT
        assert options["invoke_max_attempts"] == DEFAULT_INVOKE_MAX_ATTEMPTS
        assert options["recovery_rounds"] == DEFAULT_RECOVERY_ROUNDS

    def test_defaults_sit_within_the_maxima(self):
        limits = JobLimitSettings()
        assert DEFAULT_BATCH_CONCURRENCY <= limits.max_batch_concurrency
        assert DEFAULT_PER_TEST_TIMEOUT <= limits.max_per_test_timeout
        assert DEFAULT_INVOKE_MAX_ATTEMPTS <= limits.max_invoke_attempts
        assert DEFAULT_RECOVERY_ROUNDS <= limits.max_recovery_rounds
        assert DEFAULT_PER_TEST_TIMEOUT < limits.execution_time_limit

    def test_values_below_the_floor_are_raised(self):
        options = resolve_execution_options(
            {"batch_concurrency": 0, "invoke_max_attempts": -5, "recovery_rounds": -1},
            "cfg-1",
        )

        # A zero-permit semaphore would hang the run forever.
        assert options["batch_concurrency"] == 1
        assert options["invoke_max_attempts"] == 1
        assert options["recovery_rounds"] == 0

    @pytest.mark.parametrize("bad", ["lots", None, float("nan"), float("inf"), [1]])
    def test_unusable_values_fall_back_to_the_default_or_the_ceiling(self, bad):
        options = resolve_execution_options({"batch_concurrency": bad}, "cfg-1")

        assert 1 <= options["batch_concurrency"] <= JobLimitSettings().max_batch_concurrency

    def test_maxima_come_from_settings(self, monkeypatch):
        from rhesis.backend.app.config import settings

        monkeypatch.setenv("MAX_BATCH_CONCURRENCY", "5")
        settings.get_job_limit_settings.cache_clear()
        try:
            options = resolve_execution_options({"batch_concurrency": 20}, "cfg-1")
        finally:
            settings.get_job_limit_settings.cache_clear()

        assert options["batch_concurrency"] == 5


class TestEvaluationTimeoutSettings:
    def test_defaults(self, monkeypatch):
        monkeypatch.delenv("JUDGE_CALL_TIMEOUT", raising=False)
        monkeypatch.delenv("EVALUATION_TIMEOUT", raising=False)
        monkeypatch.delenv("MAX_EVALUATION_TIMEOUT", raising=False)

        limits = JobLimitSettings()
        assert limits.judge_call_timeout == 300
        assert limits.evaluation_timeout == 600
        assert limits.max_evaluation_timeout == 3600

    def test_environment_overrides(self, monkeypatch):
        monkeypatch.setenv("JUDGE_CALL_TIMEOUT", "450")
        monkeypatch.setenv("EVALUATION_TIMEOUT", "900")
        monkeypatch.setenv("MAX_EVALUATION_TIMEOUT", "4800")

        limits = JobLimitSettings()
        assert limits.judge_call_timeout == 450
        assert limits.evaluation_timeout == 900
        assert limits.max_evaluation_timeout == 4800

    @pytest.mark.parametrize(
        "env_var", ["JUDGE_CALL_TIMEOUT", "EVALUATION_TIMEOUT", "MAX_EVALUATION_TIMEOUT"]
    )
    @pytest.mark.parametrize("value", ["0", "-1"])
    def test_invalid_timeouts_are_rejected(self, monkeypatch, env_var, value):
        monkeypatch.setenv(env_var, value)

        with pytest.raises(ValidationError):
            JobLimitSettings()

    def test_execution_limit_follows_evaluation_timeout(self, monkeypatch):
        monkeypatch.setenv("MAX_ENDPOINT_TIMEOUT", "7200")
        monkeypatch.setenv("EVALUATION_TIMEOUT", "1800")
        monkeypatch.delenv("MAX_PER_TEST_TIMEOUT", raising=False)
        monkeypatch.delenv("EXECUTION_TIME_LIMIT", raising=False)

        limits = JobLimitSettings()

        assert limits.max_per_test_timeout == 7500
        assert limits.execution_time_limit == 9600

    def test_explicit_execution_limit_is_preserved(self, monkeypatch):
        monkeypatch.setenv("MAX_ENDPOINT_TIMEOUT", "7200")
        monkeypatch.setenv("EVALUATION_TIMEOUT", "1800")
        monkeypatch.setenv("EXECUTION_TIME_LIMIT", "10000")
        monkeypatch.delenv("MAX_PER_TEST_TIMEOUT", raising=False)

        limits = JobLimitSettings()

        assert limits.execution_time_limit == 10000


def _ctx(deadline):
    from rhesis.backend.jobs.execution.engine.context import ExecutionContext

    ctx = ExecutionContext(
        test_run=MagicMock(),
        endpoint=MagicMock(),
        organization_id="org-1",
        user_id="user-1",
    )
    ctx.deadline = deadline
    return ctx


class TestRunStopsAtItsDeadline:
    def test_plays_still_running_or_waiting_at_the_deadline_fail_with_the_reason(self):
        from rhesis.backend.jobs.execution.engine.loop import _gather
        from rhesis.backend.jobs.execution.engine.play import Play
        from rhesis.backend.jobs.execution.shared import RUN_TIME_LIMIT_ERROR

        async def _hangs(*args, **kwargs):
            await asyncio.sleep(60)

        ctx = _ctx(deadline=time.monotonic() + 0.1)
        started = time.monotonic()
        plays = [Play("t1"), Play("t2")]
        with patch("rhesis.backend.jobs.execution.engine.loop.run_play", side_effect=_hangs):
            results = asyncio.run(_gather(ctx, plays, asyncio.Semaphore(1)))

        assert time.monotonic() - started < 10
        assert ctx.deadline_exceeded is True
        assert [r["status"] for r in results] == ["failed", "failed"]
        assert all(r["error"] == RUN_TIME_LIMIT_ERROR for r in results)

    def test_no_recovery_pass_after_the_deadline(self):
        from rhesis.backend.jobs.execution.engine.loop import is_retriable_failure, run_loop
        from rhesis.backend.jobs.execution.engine.play import Play
        from rhesis.backend.jobs.execution.shared import RUN_TIME_LIMIT_ERROR

        assert not is_retriable_failure({"status": "failed", "error": RUN_TIME_LIMIT_ERROR})

        ctx = _ctx(deadline=None)
        ctx.recovery_rounds = 3
        ctx.deadline_exceeded = True
        gather = AsyncMock(return_value=[{"test_id": "t1", "status": "failed", "error": "boom"}])
        with patch("rhesis.backend.jobs.execution.engine.loop._gather", gather):
            asyncio.run(run_loop(ctx, [Play("t1")]))

        assert gather.await_count == 1

    def test_the_run_sets_the_deadline_from_settings(self):
        from rhesis.backend.jobs.execution.engine import run_plays

        test_run = MagicMock(run_config={})
        test_run.attributes = {"task_id": "task-1"}
        ctx = _ctx(deadline=None)
        ctx.test_run = test_run
        before = time.monotonic()

        engine = "rhesis.backend.jobs.execution.engine"
        with (
            patch(f"{engine}.prefetch_execution_context", return_value=ctx),
            patch(f"{engine}.update_test_run_start"),
            patch(f"{engine}.run_loop", new=MagicMock()),
            patch(f"{engine}.run_on_thread_loop", return_value=[]),
            patch(f"{engine}.is_task_revoked", return_value=False),
        ):
            run_plays(MagicMock(), test_run, [])

        limit = JobLimitSettings().execution_time_limit
        assert before + limit <= ctx.deadline <= time.monotonic() + limit


class TestCancelledPersistStillLands:
    def test_a_cancel_waits_for_the_row_being_written(self):
        import threading

        from rhesis.backend.jobs.execution.engine.writer import ResultWriter

        started, written = threading.Event(), threading.Event()

        def _slow_persist(*args, **kwargs):
            started.set()
            time.sleep(0.3)
            written.set()

        async def _main():
            writer = ResultWriter(_ctx(deadline=None))
            task = asyncio.create_task(writer.save("play"))
            while not started.is_set():
                await asyncio.sleep(0.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            # The task only ends once the write is done, so the sweep sees the row.
            assert written.is_set()
            await writer.close()

        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables"),
            patch(
                "rhesis.backend.jobs.execution.engine.persist.persist_result",
                side_effect=_slow_persist,
            ),
        ):
            asyncio.run(_main())


class TestCeleryLimitsFollowTheExecutionLimit:
    def test_visibility_timeout_outlasts_the_in_job_limit(self):
        from rhesis.backend.celery.config import CELERY_CONFIG

        visibility = CELERY_CONFIG["broker_transport_options"]["visibility_timeout"]
        assert visibility > JobLimitSettings().execution_time_limit

    def test_exploration_time_limit_is_not_retried(self):
        from rhesis.backend.app.utils.deadline import JobTimeLimitExceeded
        from rhesis.backend.jobs.base import BaseJob

        assert JobTimeLimitExceeded in BaseJob.dont_autoretry_for
