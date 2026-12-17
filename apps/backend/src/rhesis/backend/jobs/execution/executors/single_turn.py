"""Single-turn test executor."""

import logging
from typing import Any, Callable, Dict, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.app.utils.response_extractor import summarize_endpoint_failure
from rhesis.backend.jobs.execution.executors.base import BaseTestExecutor
from rhesis.backend.jobs.execution.executors.data import get_test_and_prompt
from rhesis.backend.jobs.execution.executors.output_providers import (
    OutputProvider,
    get_provider_metadata,
)
from rhesis.backend.jobs.execution.executors.results import (
    check_existing_result,
    create_test_result_record,
)
from rhesis.backend.jobs.execution.executors.runners import SingleTurnRunner

logger = logging.getLogger(__name__)


class SingleTurnTestExecutor(BaseTestExecutor):
    """
    Executor for single-turn tests (traditional request-response).

    This executor handles the classic test flow:
    1. Send a single prompt to the endpoint
    2. Receive a response
    3. Evaluate the response using configured metrics
    4. Store results

    Metrics are evaluated by the worker using the MetricEvaluator.
    """

    async def execute(
        self,
        db: Session,
        test_config_id: str,
        test_run_id: str,
        test_id: str,
        endpoint_id: str,
        organization_id: Optional[str] = None,
        user_id: Optional[str] = None,
        execution_model: Optional[Any] = None,
        evaluation_model: Optional[Any] = None,
        output_provider: Optional[OutputProvider] = None,
        on_test_phase: Optional[Callable[[str, TestPhase], None]] = None,
        repeat_index: int = 0,
    ) -> Dict[str, Any]:
        """
        Execute a single-turn test.

        Args:
            db: Database session
            test_config_id: UUID string of the test configuration
            test_run_id: UUID string of the test run
            test_id: UUID string of the test
            endpoint_id: UUID string of the endpoint
            organization_id: UUID string of the organization (optional)
            user_id: UUID string of the user (optional)
            model: Optional model override for metric evaluation
            output_provider: Optional OutputProvider. If provided, used
                instead of live endpoint invocation (e.g., for re-scoring).

        Returns:
            Dictionary with test execution results:
            {
                "test_id": str,
                "execution_time": float (milliseconds),
                "metrics": Dict[str, Any]
            }

        Raises:
            ValueError: If test or prompt is not found
            Exception: If endpoint invocation or metric evaluation fails
        """
        logger.debug(f"Executing single-turn test: {test_id}")

        try:
            # Check for existing result to avoid duplicates
            existing_result = check_existing_result(
                db, test_config_id, test_run_id, test_id, organization_id, user_id, repeat_index
            )
            if existing_result:
                logger.debug(f"Found existing result for test {test_id}")
                return existing_result

            # Retrieve test data
            test, prompt_content, expected_response = get_test_and_prompt(
                db, test_id, organization_id
            )

            # Load test_configuration for metric override support
            # Metric resolution priority: execution-time > test set > requirement
            test_config = None
            test_set = None
            if test_config_id:
                test_config = (
                    db.query(TestConfiguration)
                    .filter(TestConfiguration.id == UUID(test_config_id))
                    .first()
                )
                if test_config:
                    test_set = test_config.test_set

            # Create test execution context for trace linking
            # Note: test_result_id will be None initially, created after execution
            test_execution_context = {
                "test_run_id": test_run_id,
                "test_id": test_id,
                "test_configuration_id": test_config_id,
                "repeat_index": repeat_index,
            }

            # Run core execution (shared with in-place service)
            runner = SingleTurnRunner()
            execution_time, processed_result, metrics_results = await runner.run(
                db=db,
                test=test,
                endpoint_id=endpoint_id,
                organization_id=organization_id,
                user_id=user_id,
                model=evaluation_model,
                prompt_content=prompt_content,
                expected_response=expected_response,
                evaluate_metrics=True,
                test_execution_context=test_execution_context,
                test_set=test_set,
                test_configuration=test_config,
                output_provider=output_provider,
                on_test_phase=on_test_phase,
            )

            # Persist to database and link traces
            test_result_id = create_test_result_record(
                db=db,
                test=test,
                test_config_id=test_config_id,
                test_run_id=test_run_id,
                test_id=test_id,
                organization_id=organization_id,
                user_id=user_id,
                execution_time=execution_time,
                metrics_results=metrics_results,
                processed_result=processed_result,
                metadata=get_provider_metadata(output_provider),
                repeat_index=repeat_index,
            )

            # Return execution summary
            logger.debug(f"Test execution completed: {test_id}")
            summary: Dict[str, Any] = {
                "test_id": test_id,
                "test_result_id": str(test_result_id) if test_result_id else None,
                "execution_time": execution_time,
                "metrics": metrics_results,
            }
            # The row is persisted as Error either way; this is what lets the caller
            # narrate *why* in the activity log instead of reporting a bare "completed".
            endpoint_failure = summarize_endpoint_failure(processed_result)
            if endpoint_failure:
                summary["endpoint_error"] = endpoint_failure
            return summary

        except Exception as e:
            logger.error(
                f"Test execution failed for {test_id}: {str(e)}",
                exc_info=True,
            )
            raise
