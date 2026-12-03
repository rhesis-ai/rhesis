"""
Execution mode configuration utilities.

This module provides helper functions for working with execution modes
and test types.
"""

import logging

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.run_config import run_config_of
from rhesis.backend.jobs.enums import ExecutionMode, TestType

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


def get_test_type(test: Test) -> TestType:
    """
    Get the test type from a test model.
    Defaults to Single-Turn if not specified or if test_type is not found.

    Args:
        test: Test model instance

    Returns:
        TestType: The test type (Single-Turn or Multi-Turn)
    """
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.orm import object_session
    from sqlalchemy.orm.attributes import set_committed_value
    from sqlalchemy.orm.state import InstanceState

    from rhesis.backend.app.models.type_lookup import TypeLookup

    # Don't assume `test.test_type` is eager-loaded -- this also runs from ORM event
    # listeners (e.g. Test.to_searchable_text), so fall back to a lookup by
    # test_type_id. isinstance-guarded: tests pass plain Mock() doubles with no
    # real load state.
    state = sa_inspect(test, raiseerr=False)
    if not isinstance(state, InstanceState) or "test_type" not in state.unloaded:
        test_type = test.test_type
    elif test.test_type_id and (sess := object_session(test)) is not None:
        with sess.no_autoflush:
            test_type = sess.get(TypeLookup, test.test_type_id)
        # Cache it on the instance. The batch path expunges its Test objects and
        # re-checks the type afterwards, and without this the lookup above leaves
        # the relationship unloaded, so the detached re-check found no session and
        # silently downgraded Multi-Turn tests to Single-Turn.
        # set_committed_value populates without emitting SQL or dirtying the
        # instance, so it stays safe inside the ORM event listeners above.
        if test_type is not None:
            set_committed_value(test, "test_type", test_type)
    else:
        test_type = None

    if not test_type:
        # A set test_type_id we could not resolve is a bug, not an untyped test:
        # returning Single-Turn here runs multi-turn tests down the wrong path.
        if getattr(test, "test_type_id", None):
            logger.warning(
                f"Test {test.id} has test_type_id={test.test_type_id} but it could not be "
                "resolved (detached instance with no session?); defaulting to Single-Turn"
            )
        else:
            logger.debug(f"Test {test.id} has no test_type set, defaulting to Single-Turn")
        return TestType.SINGLE_TURN

    # Get the type_value from the TypeLookup relationship
    test_type_value = test_type.type_value

    # Try to match against TestType enum values
    try:
        return TestType(test_type_value)
    except ValueError:
        logger.warning(
            f"Test {test.id} has unknown test_type '{test_type_value}', defaulting to Single-Turn"
        )
        return TestType.SINGLE_TURN


def is_multi_turn_test(test: Test) -> bool:
    """
    Check if a test is a multi-turn test.

    Args:
        test: Test model instance

    Returns:
        bool: True if the test is multi-turn, False otherwise
    """
    return get_test_type(test) == TestType.MULTI_TURN


def is_single_turn_test(test: Test) -> bool:
    """
    Check if a test is a single-turn test.

    Args:
        test: Test model instance

    Returns:
        bool: True if the test is single-turn, False otherwise
    """
    return get_test_type(test) == TestType.SINGLE_TURN


def get_test_type_description(test_type: TestType) -> str:
    """
    Get a human-readable description of a test type.

    Args:
        test_type: TestType enum value

    Returns:
        str: Description of the test type
    """
    descriptions = {
        TestType.SINGLE_TURN: (
            "Single-turn test: Traditional request-response test with a single prompt "
            "and expected response. Metrics are evaluated by the worker."
        ),
        TestType.MULTI_TURN: (
            "Multi-turn test: Agentic conversation test using Penelope. The agent "
            "interacts with the endpoint over multiple turns to achieve a goal. "
            "Goal achievement and metrics are evaluated by Penelope."
        ),
    }

    return descriptions.get(test_type, "Unknown test type")
