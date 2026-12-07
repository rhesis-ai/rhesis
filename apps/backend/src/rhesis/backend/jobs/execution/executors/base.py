"""
Base test executor interface.

Defines the abstract base class for all test executors following the Strategy Pattern.
"""

from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.jobs.execution.executors.output_providers import (
    OutputProvider,
)


class BaseTestExecutor(ABC):
    """
    Abstract base class for test executors.

    All test executors must implement the execute() method which takes standard
    test execution parameters and returns a standardized result dictionary.

    The Strategy Pattern allows different test types to have completely different
    execution logic while maintaining a consistent interface.
    """

    @abstractmethod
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
        Execute a test and return standardized results.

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
            output_provider: Optional OutputProvider for obtaining test
                output. If None, the executor uses its default provider
                (live endpoint invocation or Penelope execution).
            on_test_phase: Optional (test_id, phase) callback for live phase
                transitions -- fired with "evaluating" once the model has
                answered and metric evaluation is about to begin.
            repeat_index: Which repeat of the test within its run, from 0.

        Returns:
            Dictionary with standardized structure:
            {
                "test_id": str,
                "execution_time": float (milliseconds),
                "metrics": Dict[str, Any]
            }

        Raises:
            ValueError: If test or required data is not found
            Exception: If execution fails
        """
        pass
