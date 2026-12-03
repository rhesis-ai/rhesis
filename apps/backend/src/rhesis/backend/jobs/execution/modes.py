"""
Execution mode configuration utilities.

Helper functions for working with a run's execution mode.
"""

import logging

from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.run_config import run_config_of
from rhesis.backend.jobs.enums import ExecutionMode

logger = logging.getLogger(__name__)


def get_execution_mode(test_run: TestRun) -> ExecutionMode:
    """The run's execution mode; Parallel when it names none or an unknown one."""
    execution_mode = run_config_of(test_run).get("execution_mode", ExecutionMode.PARALLEL)
    try:
        return ExecutionMode(execution_mode)
    except ValueError:
        logger.warning(
            f"Invalid execution_mode '{execution_mode}' on test run {test_run.id}, "
            "defaulting to Parallel"
        )
        return ExecutionMode.PARALLEL


def get_mode_description(execution_mode: ExecutionMode) -> str:
    """
    Get a human-readable description of an execution mode.

    Args:
        execution_mode: ExecutionMode enum value

    Returns:
        str: Description of the execution mode
    """
    descriptions = {
        ExecutionMode.SEQUENTIAL: (
            "Tests are executed one after another in sequence. "
            "This prevents overwhelming endpoints but takes longer to complete."
        ),
        ExecutionMode.PARALLEL: (
            "Tests are executed simultaneously using multiple workers. "
            "This is faster but may overwhelm endpoints with high load."
        ),
    }

    return descriptions.get(execution_mode, "Unknown execution mode")


def get_mode_recommendations() -> dict:
    """
    Get recommendations for when to use each execution mode.

    Returns:
        dict: Recommendations for each execution mode
    """
    return {
        ExecutionMode.SEQUENTIAL: {
            "use_when": [
                "Testing endpoints that can't handle high concurrent load",
                "Tests have dependencies or need to run in a specific order",
                "Debugging test execution issues",
                "Endpoints with rate limiting",
                "Limited endpoint resources",
            ],
            "pros": [
                "Prevents endpoint overload",
                "Easier to debug individual test failures",
                "Predictable resource usage",
                "Better for rate-limited endpoints",
            ],
            "cons": [
                "Slower overall execution time",
                "Less efficient resource utilization",
                "Longer wait times for results",
            ],
        },
        ExecutionMode.PARALLEL: {
            "use_when": [
                "Endpoints can handle concurrent requests",
                "Tests are independent of each other",
                "You need faster test execution",
                "Scalable endpoints without rate limits",
                "High-performance testing scenarios",
            ],
            "pros": [
                "Faster overall execution time",
                "Better resource utilization",
                "Scales with available workers",
                "Efficient for large test suites",
            ],
            "cons": [
                "May overwhelm endpoints",
                "Harder to debug concurrent failures",
                "Requires more system resources",
                "May hit rate limits",
            ],
        },
    }


# ============================================================================
# TEST TYPE UTILITIES
# ============================================================================

