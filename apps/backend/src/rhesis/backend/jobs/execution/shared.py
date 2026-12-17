"""What the engine and a re-score share: the thread's loop, revoke checks, the run's start
and its hand-off to the results collection."""

import asyncio
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import schemas
from rhesis.backend.app.config.settings import get_job_limit_settings
from rhesis.backend.app.crud.test_run import update_test_run
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.jobs.enums import ExecutionMode
from rhesis.backend.jobs.execution.results import collect_results

logger = logging.getLogger(__name__)

# Per-thread event loop, reused across tests in the same Celery worker thread.
# Thread-local (not process-global) so it is safe under --pool threads.
_thread_local = threading.local()


# Recorded for tests stopped because the run reached its wall-clock limit.
RUN_TIME_LIMIT_ERROR = "Run time limit reached"
# Starts the error for a test stopped by the per-test limit; recovery rounds skip these.
PER_TEST_TIMEOUT_ERROR = "Per-test time limit reached"
# Starts the error for a TimeoutError raised inside a test, after its own retries.
CALL_TIMEOUT_ERROR = "Endpoint call timed out"


def error_test_output(message: str) -> Dict[str, Any]:
    """``test_output`` for a test that produced no response, in the invoker's error shape.

    ``error`` is a flag and the text sits in ``output``/``message``, which is what the
    detail views read. ``status: error`` keeps the row an execution error even for a
    test with no planned metrics (see executors.results._no_metrics_applied).
    """
    return {"output": message, "message": message, "error": True, "status": "error"}


def run_deadline() -> float:
    """The time.monotonic() value at which a test run starting now must stop.

    Enforced by the run itself: Celery's time limits do nothing under --pool threads.
    """
    return time.monotonic() + get_job_limit_settings().execution_time_limit


def run_on_thread_loop(coro):
    """Run a coroutine on the calling thread's persistent event loop.

    Never use ``asyncio.run()`` per test instead of this. It closes the loop each
    time, and anything cached across tests that holds loop-bound resources breaks
    on the next call:

    - ``redis.asyncio`` clients are bound to the loop that created them, and the
      SDK RPC client is cached per thread. A closed loop leaves its pooled
      connections dead, so every other SDK test failed with "Event loop is closed"
      surfacing as "Failed to send request to SDK".

    LiteLLM's logging worker is per loop (see
    ``rhesis.sdk.async_utils.use_per_loop_litellm_logging_worker``), so several
    threads each on their own loop don't disturb each other's logging.
    """
    loop = getattr(_thread_local, "loop", None)
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        _thread_local.loop = loop
    return loop.run_until_complete(coro)


def is_task_revoked(task_id: Optional[str]) -> bool:
    """Return True if the Celery task has been revoked.

    Checks the worker-process in-memory revoke set -- a pure dict lookup with
    no I/O. Safe to call from any thread or coroutine running inside the
    worker. Returns False if called outside a worker (e.g. in tests), or if
    no task id is available.

    The test-run and the job cancel endpoints both revoke, which fills the same set
    whether the task has started or not.
    """
    if not task_id:
        return False
    try:
        from celery.worker.state import revoked as _revoked  # noqa: PLC0415

        return task_id in _revoked
    except Exception:
        return False


def update_test_run_start(
    session: Session,
    test_run: TestRun,
    execution_mode: ExecutionMode,
    total_tests: int,
    start_time: datetime,
    **extra_attributes,
) -> None:
    """Record the run's start, committed so other workers see it at once."""
    attributes = test_run.attributes.copy() if test_run.attributes else {}
    attributes.update(
        {
            "execution_mode": execution_mode.value,
            "started_at": start_time.isoformat(),
            "total_tests": total_tests,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            **extra_attributes,
        }
    )

    update_test_run(
        session,
        test_run.id,
        schemas.TestRunUpdate(attributes=attributes),
        organization_id=str(test_run.organization_id) if test_run.organization_id else None,
        user_id=str(test_run.user_id) if test_run.user_id else None,
    )
    session.commit()


def create_execution_result(
    test_run: TestRun,
    total_tests: int,
    execution_mode: ExecutionMode,
    **extra_data,
) -> Dict[str, Any]:
    """What the execution job returns."""
    result = {
        "test_run_id": str(test_run.id),
        "test_set_id": str(test_run.test_set_id),
        "total_tests": total_tests,
        "execution_mode": execution_mode.value,
        **extra_data,
    }

    return result


def trigger_results_collection(test_run: TestRun, results: List[Dict[str, Any]]) -> Any:
    """Queue ``collect_results`` for the run: its stats, usage, schedule outcome and
    notifications. It reads the stored rows, so only each play's status travels."""
    from rhesis.backend.app.services.dev_run.run_usage import flush_run_usage

    test_run_id = str(test_run.id)
    # Before queueing: collection takes the run's tally and may start at once elsewhere.
    flush_run_usage(test_run_id)
    logger.info(f"Triggering results collection for test run {test_run_id}")
    task = collect_results.s([result.get("status") for result in results]).set(
        # BaseJob.before_start reads the tenant and the run from the headers.
        headers={
            "organization_id": str(test_run.organization_id) if test_run.organization_id else None,
            "user_id": str(test_run.user_id) if test_run.user_id else None,
            "project_id": str(test_run.project_id) if test_run.project_id else None,
            "test_run_id": test_run_id,
        }
    )
    return task.apply_async()
