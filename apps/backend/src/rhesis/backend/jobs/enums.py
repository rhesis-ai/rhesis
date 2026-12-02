"""Enum definitions and constants used by background jobs throughout the application."""

from enum import Enum

from rhesis.backend.app.constants import (
    ExecutionMode,  # noqa: F401 — re-export
    TestResultStatus,
    TestType,  # noqa: F401 — re-export
)

# Backward-compatible aliases
ResultStatus = TestResultStatus

# Metrics constants
DEFAULT_METRIC_WORKERS = 5

# Task retry configuration
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BACKOFF_MAX = 600  # 10 minutes


class RunStatus(str, Enum):
    """
    Enum for test run statuses.

    Status reflects execution completion, not test assertion results:
    - QUEUED: Test run created, waiting for a worker to pick it up
    - PROGRESS: Test run is currently executing
    - COMPLETED: All tests executed (regardless of pass/fail results)
    - PARTIAL: Some tests executed, some couldn't (incomplete execution)
    - FAILED: All tests had execution errors (none could execute)
    """

    QUEUED = "Queued"
    PROGRESS = "Progress"
    COMPLETED = "Completed"
    PARTIAL = "Partial"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


