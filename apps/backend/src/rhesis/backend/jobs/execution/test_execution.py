"""
Test execution entry point and backward compatibility layer.

This module provides the main execute_test() entry point which delegates to
appropriate executors based on test type (Strategy Pattern).

Helper functions are re-exported from executors.shared for backward compatibility
with existing tests and code.
"""

import logging
from typing import Any, Callable, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.services.test_run_timing import TestPhase

# Import factory for executor creation
from rhesis.backend.jobs.execution.executors import create_executor

# Import get_test_and_prompt from data module
from rhesis.backend.jobs.execution.executors.data import get_test_and_prompt

# Import output providers for re-scoring and trace evaluation
from rhesis.backend.jobs.execution.executors.output_providers import (
    TestResultOutput,
    TraceOutput,
)

logger = logging.getLogger(__name__)

# ============================================================================
# MAIN EXECUTION FUNCTION (Strategy Pattern Entry Point)
# ============================================================================


async def execute_test(
    db: Session,
    test_config_id: str,
    test_run_id: str,
    test_id: str,
    endpoint_id: str,
    organization_id: Optional[str] = None,
    user_id: Optional[str] = None,
    execution_model: Optional[Any] = None,
    evaluation_model: Optional[Any] = None,
    reference_test_run_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    on_test_phase: Optional[Callable[[str, TestPhase], None]] = None,
    repeat_index: int = 0,
) -> Dict[str, Any]:
    """
    Execute a test and return its results.

    This function is the main entry point for test execution. It uses the Strategy
    Pattern to delegate to the appropriate executor based on the test's type:
    - Single-Turn tests -> SingleTurnTestExecutor
    - Multi-Turn tests -> MultiTurnTestExecutor
    - Future types -> New executors can be added without modifying this code

    Args:
        db: Database session
        test_config_id: UUID string of the test configuration
        test_run_id: UUID string of the test run
        test_id: UUID string of the test
        endpoint_id: UUID string of the endpoint
        organization_id: UUID string of the organization (optional)
        user_id: UUID string of the user (optional)
        execution_model: Optional model for multi-turn execution (Penelope)
        evaluation_model: Optional model override for metric evaluation
        reference_test_run_id: Optional UUID string of a previous test run
            to re-score. When provided, output is loaded from stored
            TestResults instead of invoking the endpoint.
        trace_id: Optional trace ID for trace-based evaluation. When
            provided, output is loaded from stored Trace records.
        on_test_phase: Optional (test_id, phase) callback for live phase
            transitions, forwarded to the executor. Only the sequential
            execution path passes this; batch has its own equivalent
            wired at a different layer (jobs/execution/batch/runner.py).
        repeat_index: Which repeat of the test within its run, from 0.

    Returns:
        Dictionary with test execution results containing:
        - test_id: The test ID
        - execution_time: Time taken in milliseconds
        - metrics: Dictionary of metric evaluation results

    Raises:
        ValueError: If test or prompt is not found
        Exception: If test execution fails
    """
    logger.info(f"Starting test execution for test {test_id}")

    try:
        # Create output provider based on mode
        output_provider = None
        if reference_test_run_id:
            output_provider = TestResultOutput(reference_test_run_id)
            logger.info(f"Re-scoring test {test_id} from run {reference_test_run_id}")
        elif trace_id:
            output_provider = TraceOutput(trace_id)
            logger.info(f"Evaluating test {test_id} from trace {trace_id}")
        # else: None -> runner uses its default (live execution)

        # Retrieve test to determine type
        test, _, _ = get_test_and_prompt(db, test_id, organization_id)
        logger.debug(f"Retrieved test {test_id}, determining executor...")

        # Create appropriate executor based on test type (Strategy Pattern)
        executor = create_executor(test)

        result = await executor.execute(
            db=db,
            test_config_id=test_config_id,
            test_run_id=test_run_id,
            test_id=test_id,
            endpoint_id=endpoint_id,
            organization_id=organization_id,
            user_id=user_id,
            execution_model=execution_model,
            evaluation_model=evaluation_model,
            output_provider=output_provider,
            on_test_phase=on_test_phase,
            repeat_index=repeat_index,
        )

        logger.info(f"Test execution completed successfully for test {test_id}")
        return result

    except Exception as e:
        logger.error(
            f"Test execution failed for test {test_id}: {str(e)}",
            exc_info=True,
        )
        raise


# ============================================================================
# BACKWARD COMPATIBILITY NOTES
# ============================================================================
#
# This module maintains backward compatibility by:
#
# 1. execute_test() function signature remains unchanged
# 2. Helper functions (get_test_and_prompt, get_test_metrics, etc.) are
#    re-exported from executors.shared
# 3. Return value structure remains the same across all executor types
#
# Existing code and tests should continue to work without modifications:
#
#   from rhesis.backend.jobs.execution.test_execution import (
#       execute_test,              # Main entry point
#       get_test_and_prompt,       # Helper functions
#       get_test_metrics,
#       prepare_metric_configs,
#   )
#
# New code can use executors directly for more control:
#
#   from rhesis.backend.jobs.execution.executors import (
#       create_executor,
#       SingleTurnTestExecutor,
#       MultiTurnTestExecutor,
#   )
#
# ============================================================================
