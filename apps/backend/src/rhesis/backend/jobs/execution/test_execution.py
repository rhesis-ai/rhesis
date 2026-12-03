"""Run one test of a test run and store its result."""

import logging
from typing import Any, Callable, Dict, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.app.utils.response_extractor import summarize_endpoint_failure
from rhesis.backend.jobs.execution.executors.data import get_test
from rhesis.backend.jobs.execution.executors.output_providers import (
    OutputProvider,
    TestResultOutput,
    TraceOutput,
)
from rhesis.backend.jobs.execution.executors.results import (
    check_existing_result,
    create_test_result_record,
)
from rhesis.backend.jobs.execution.executors.runners import TestRunner

logger = logging.getLogger(__name__)


async def execute_test(
    db: Session,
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
) -> Dict[str, Any]:
    """Run a test, evaluate it and store the result; a summary of what happened.

    ``execution_model`` is Penelope's, for a test that simulates. ``reference_test_run_id``
    re-scores that run's stored output instead of running the test; ``trace_id`` evaluates
    a stored trace. ``on_test_phase`` reports live phase changes (the sequential path only;
    batch wires its own in jobs/execution/batch/runner.py).

    Raises:
        ValueError: If the test is gone
    """
    logger.info(f"Starting test execution for test {test_id}")

    output_provider: Optional[OutputProvider] = None
    if reference_test_run_id:
        output_provider = TestResultOutput(reference_test_run_id)
        logger.info(f"Re-scoring test {test_id} from run {reference_test_run_id}")
    elif trace_id:
        output_provider = TraceOutput(trace_id)
        logger.info(f"Evaluating test {test_id} from trace {trace_id}")

    existing_result = check_existing_result(db, test_run_id, test_id, organization_id, user_id)
    if existing_result:
        logger.debug(f"Found existing result for test {test_id}")
        return existing_result

    test = get_test(db, test_id, organization_id)
    # The run's own metrics come first: execution-time > test set > requirement
    test_run = db.get(TestRun, UUID(test_run_id))

    execution_time, output, metrics_results = await TestRunner().run(
        db=db,
        test=test,
        endpoint_id=endpoint_id,
        organization_id=organization_id,
        user_id=user_id,
        execution_model=execution_model,
        evaluation_model=evaluation_model,
        test_execution_context={
            "test_run_id": test_run_id,
            "test_id": test_id,
        },
        test_set=test_run.test_set if test_run else None,
        test_run=test_run,
        output_provider=output_provider,
        on_test_phase=on_test_phase,
    )

    test_result_id = create_test_result_record(
        db=db,
        test=test,
        test_run_id=test_run_id,
        test_id=test_id,
        organization_id=organization_id,
        user_id=user_id,
        metrics_results=metrics_results,
        processed_result=output,
    )

    summary: Dict[str, Any] = {
        "test_id": test_id,
        "test_result_id": str(test_result_id) if test_result_id else None,
        "execution_time": execution_time,
        "metrics": metrics_results,
    }
    # The row is stored as Error either way; this lets the caller say why in the activity log.
    endpoint_failure = summarize_endpoint_failure(output)
    if endpoint_failure:
        summary["endpoint_error"] = endpoint_failure
    logger.info(f"Test execution completed for test {test_id}")
    return summary
