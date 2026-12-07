"""
Output providers for test execution.

- LiveOutput: the test's conversation with its endpoint, Penelope included when it simulates

A re-score judges stored traces in jobs/execution/rescore.py instead.
"""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, NamedTuple, Optional
from uuid import UUID

from rhesis.backend.app.services.run_config import run_parameters

logger = logging.getLogger(__name__)


def _load_run_params(db, test_execution_context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Load resolved parameter snapshot from the TestRun attributes.

    Returns an empty dict when no parameters are available, so callers
    can always do ``if params: input_data["params"] = params``.
    """
    if not test_execution_context:
        return {}
    test_run_id = test_execution_context.get("test_run_id")
    if not test_run_id:
        return {}
    try:
        from rhesis.backend.app.models.test_run import TestRun

        run = db.query(TestRun).filter(TestRun.id == UUID(test_run_id)).first()
        if run:
            return run_parameters(run)
    except Exception as e:
        logger.warning("Failed to load run parameters for %s: %s", test_run_id, e)
    return {}


@dataclass
class TestOutput:
    """Output from a test, regardless of how it was obtained."""

    response: Dict[str, Any]  # Endpoint response or conversation summary
    execution_time: float = 0.0  # ms
    # False when the run produced nothing to judge (see conversation.Conversation).
    scoreable: bool = True


class OutputProvider(ABC):
    """Gets test output from some source."""

    @abstractmethod
    async def get_output(self, **kwargs) -> TestOutput:
        """Obtain test output from the provider's source.

        Each provider accepts keyword arguments relevant to its source.
        Common kwargs include: db, endpoint_id, organization_id, user_id,
        test_execution_context, test.

        Returns:
            TestOutput containing the response and metadata.
        """
        ...


class ContractResolution(NamedTuple):
    contract: Optional[Dict[str, Any]]
    usable: bool
    # Why the contract can't be used, worded for the user; empty when it can.
    reason: str = ""


def unusable_contract_error(reason: str) -> str:
    """The error a test that can't be scored reports instead of running."""
    return f"The test was not run because it could not be scored. {reason}".strip()


def resolve_contract(db, test, user_id: Optional[str], model: Any = None) -> ContractResolution:
    """The evaluation contract a simulated test runs with, interpreted on first use.

    ``ensure_contract`` sets it on the test without committing: the request or Celery task
    scope around every caller commits it, and a commit here could land ahead of that scope's
    other pending writes. ``model`` is the run's evaluation model; without one the user's
    default is resolved.

    ``usable`` is False only when an interpretation came back too unsure to score: the test
    then reports Error, never a verdict nobody should trust. A test that doesn't simulate has
    nothing to interpret and is ``(None, True)``.
    """
    from rhesis.backend.app.schemas.evaluation_contract import authored_fields
    from rhesis.backend.app.services.test_interpretation import (
        contract_usability,
        ensure_contract,
    )

    if authored_fields(test) is None:
        return ContractResolution(None, True)

    evaluation_contract = ensure_contract(db, test, user_id=user_id, model=model)
    usable, reason = contract_usability(evaluation_contract)
    if not usable:
        logger.warning("Test %s has no usable evaluation contract: %s", test.id, reason)
        return ContractResolution(None, False, reason)
    return ContractResolution(evaluation_contract.model_dump(mode="json", exclude_none=True), True)


class LiveOutput(OutputProvider):
    """Live output: the test's conversation with its endpoint (see conversation.py)."""

    def __init__(self, model=None, evaluation_model=None, invoke_attempts: Optional[int] = None):
        """``model`` is Penelope's; ``invoke_attempts`` defaults to a run's, pass 1 when a
        client waits on the answer."""
        from rhesis.backend.jobs.execution.batch.context import DEFAULT_INVOKE_MAX_ATTEMPTS

        self.model = model
        self.evaluation_model = evaluation_model
        self.invoke_attempts = invoke_attempts or DEFAULT_INVOKE_MAX_ATTEMPTS

    async def get_output(
        self,
        *,
        db,
        test,
        endpoint_id,
        organization_id,
        user_id,
        test_execution_context=None,
        params=None,
        **kwargs,
    ) -> TestOutput:
        from rhesis.backend.app.crud.endpoint import get_endpoint
        from rhesis.backend.app.services.invokers.tracing import persist_deferred_trace
        from rhesis.backend.jobs.execution.conversation import run_conversation
        from rhesis.backend.jobs.execution.executors.data import load_test_files
        from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

        start_time = datetime.now(timezone.utc)
        endpoint = get_endpoint(db, UUID(str(endpoint_id)), organization_id, None)
        if endpoint is None:
            raise ValueError(f"Endpoint {endpoint_id} not found or not accessible")

        target = BackendEndpointTarget(
            endpoint=endpoint,
            organization_id=organization_id,
            user_id=user_id,
            project_id=str(endpoint.project_id) if endpoint.project_id else None,
            test_execution_context=test_execution_context,
            invoke_max_attempts=self.invoke_attempts,
            params=params if params is not None else _load_run_params(db, test_execution_context),
            test_parameters=test.test_parameters,
            raise_transient=False,
        )

        async def _resolve_contract() -> ContractResolution:
            return resolve_contract(db, test, user_id, self.evaluation_model)

        conversation = await run_conversation(
            test,
            target,
            load_test_files(db, test.id),
            self._penelope_agent() if test.simulate else None,
            _resolve_contract,
        )
        for trace in target.deferred_traces:
            persist_deferred_trace(db, trace)
        return TestOutput(
            response=conversation.output,
            execution_time=(datetime.now(timezone.utc) - start_time).total_seconds() * 1000,
            scoreable=conversation.scoreable,
        )

    def _penelope_agent(self) -> Any:
        if not self.model:
            return None
        from rhesis.backend.app.utils.usage_tracking import stamp_usage_provenance
        from rhesis.backend.app.utils.user_model_utils import ensure_language_model
        from rhesis.penelope import PenelopeAgent

        # See the fuller note in batch/runner.py.
        agent = PenelopeAgent(model=ensure_language_model(self.model))
        stamp_usage_provenance(agent.model, metered=True)
        return agent
