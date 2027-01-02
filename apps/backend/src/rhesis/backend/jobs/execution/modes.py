"""
Execution mode configuration utilities.

This module provides helper functions for working with execution modes
and test types in test configurations.
"""

import logging

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.jobs.enums import ExecutionMode, TestType

logger = logging.getLogger(__name__)


def get_execution_mode(test_config: TestConfiguration) -> ExecutionMode:
    """
    Get the execution mode from test configuration attributes.
    Defaults to Parallel if not specified.

    Args:
        test_config: TestConfiguration object

    Returns:
        ExecutionMode: The execution mode (Sequential or Parallel)
    """
    if not test_config.attributes:
        return ExecutionMode.PARALLEL

    execution_mode = test_config.attributes.get("execution_mode", ExecutionMode.PARALLEL)

    # Ensure it's a valid ExecutionMode
    if isinstance(execution_mode, str):
        try:
            return ExecutionMode(execution_mode)
        except ValueError:
            logger.warning(
                f"Invalid execution_mode '{execution_mode}' in test config "
                f"{test_config.id}, defaulting to Parallel"
            )
            return ExecutionMode.PARALLEL

    return execution_mode if isinstance(execution_mode, ExecutionMode) else ExecutionMode.PARALLEL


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
