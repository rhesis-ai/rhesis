"""Runs one test and returns its result, without a test run or a stored result.

The same flow as a run's tests (``jobs/execution/batch``), for one test a client waits on.
The endpoint's trace is still saved, as for any call to it.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

import anyio
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestResultStatus
from rhesis.backend.app.crud import endpoint as endpoint_crud
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.database import bind_scope_to_session
from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.services.invokers.tracing import persist_deferred_traces
from rhesis.backend.app.services.run_models import (
    RunModelNeeds,
    build_models,
    metric_backends,
    model_needs,
)
from rhesis.backend.app.services.usage import dispatch_accrual
from rhesis.backend.jobs.execution.batch.context import ExecutionContext, prefetch_single_test
from rhesis.backend.jobs.execution.batch.evaluation import score
from rhesis.backend.jobs.execution.batch.invocation import TestOutput, get_output
from rhesis.backend.jobs.execution.batch.persist import signal_conversation_complete_for
from rhesis.backend.jobs.execution.batch.runner import build_evaluator, build_penelope
from rhesis.backend.jobs.execution.executors.data import get_test_and_prompt, get_test_metrics
from rhesis.backend.jobs.execution.executors.metrics import determine_status_from_metrics
from rhesis.backend.jobs.execution.modes import is_multi_turn_test

logger = logging.getLogger(__name__)


async def execute_test_in_place(
    db: Session,
    request_data: Dict[str, Any],
    endpoint_id: str,
    organization_id: str,
    user_id: str,
    evaluate_metrics: bool = True,
    current_user: Optional[models.User] = None,
) -> Dict[str, Any]:
    """Run an existing test (``test_id``) or one defined in the request.

    ``db`` is only used in worker threads, one step at a time: this runs on the server's
    event loop.

    Args:
        db: Database session
        request_data: Test data - either test_id or complete test definition
        endpoint_id: Endpoint to execute against
        organization_id: Organization ID
        user_id: User ID
        evaluate_metrics: Whether to evaluate and return test_metrics
        current_user: The caller. When given, a model the test uses that cannot
            be built is refused instead of falling back to the default.

    Returns:
        Dictionary matching TestExecuteResponse

    Raises:
        ValueError: If test or endpoint not found, or invalid configuration
        ModelNotConfiguredError: If a model the test uses cannot be built
    """
    ctx, test, prompt_content, expected_response = await anyio.to_thread.run_sync(
        _prepare_execution,
        db,
        request_data,
        endpoint_id,
        organization_id,
        user_id,
        evaluate_metrics,
        current_user,
    )
    test_id, multi_turn = str(test.id), is_multi_turn_test(test)
    logger.info(
        f"[InPlaceExecution] Executing {'multi-turn' if multi_turn else 'single-turn'} "
        f"test {test_id}"
    )

    penelope = await build_penelope(ctx) if multi_turn and ctx.execution_model else None
    output = await get_output(ctx, test, test_id, prompt_content, penelope_agent=penelope)
    metrics: Dict[str, Any] = {}
    if evaluate_metrics:
        metrics = await score(
            ctx, build_evaluator(ctx), test, test_id, output, prompt_content, expected_response
        )
    if output.traces:
        await anyio.to_thread.run_sync(_save_traces, db, ctx, output, multi_turn)

    # Same unit and timing as a batch run: one test executed, counted once it finishes.
    dispatch_accrual(organization_id, QuotaResource.TEST_EXECUTIONS, 1)
    return _response(test, output, metrics if evaluate_metrics else None, multi_turn)


def _save_traces(db: Session, ctx: ExecutionContext, output: TestOutput, multi_turn: bool) -> None:
    persist_deferred_traces(db, output.traces)
    if multi_turn:
        signal_conversation_complete_for(ctx, output.traces)


def _response(
    test: Any, output: TestOutput, metrics: Optional[Dict[str, Any]], multi_turn: bool
) -> Dict[str, Any]:
    """``metrics`` is None when none were asked for. A single-turn test nothing judged
    returns no ``test_metrics`` either; a conversation returns them empty."""
    test_metrics = None
    status = TestResultStatus.ERROR.value
    if metrics or (metrics is not None and multi_turn):
        test_metrics = {"execution_time": output.execution_time, "metrics": metrics}
        status = determine_status_from_metrics(metrics)
    return {
        "test_id": str(test.id),
        "prompt_id": str(test.prompt_id) if test.prompt_id and not multi_turn else None,
        "execution_time": output.execution_time,
        "test_output": output.response,
        "test_metrics": test_metrics,
        "status": status,
        "test_configuration": test.test_configuration if multi_turn else None,
    }


def _log_resolved_models(user_id: str, evaluation_model: Any, execution_model: Any) -> None:
    """Name the models a run picked, for support when a result looks wrong."""
    for purpose, model in (("evaluation", evaluation_model), ("execution", execution_model)):
        if model is None:
            name = "not needed"
        else:
            name = model if isinstance(model, str) else type(model).__name__
        logger.info(f"[InPlaceExecution] Using {purpose} model for user {user_id}: {name}")


def _load_test_for_execution(
    db: Session, request_data: Dict[str, Any], organization_id: str, user_id: str
) -> Tuple[Any, str, str, str]:
    """Resolve the test to run, existing or inline. Returns (test, id, prompt, expected)."""
    test_id: Optional[str] = request_data.get("test_id")

    if test_id:
        # Use existing test - fetch from database
        logger.info(f"[InPlaceExecution] Using existing test: {test_id}")
        test = test_crud.get_test(
            db, test_id=test_id, organization_id=organization_id, user_id=user_id
        )
        if not test:
            raise ValueError(f"Test not found: {test_id}")

        # Validate test and get prompt data from database
        test, prompt_content, expected_response = get_test_and_prompt(db, test_id, organization_id)
        return test, test_id, prompt_content, expected_response

    # Create inline test object (looks up requirement for metrics)
    logger.info("[InPlaceExecution] Creating inline test object")
    test = _create_inplace_test(request_data, organization_id, user_id, db)

    # Extract prompt/config data directly from request
    prompt_content = ""
    expected_response = ""
    if hasattr(test, "prompt") and test.prompt:
        prompt_content = test.prompt.get("content", "")
        expected_response = test.prompt.get("expected_response", "")
    return test, str(test.id), prompt_content, expected_response


def _model_needs(db: Session, test: Any, metrics: List[models.Metric]) -> RunModelNeeds:
    """Which models this one test uses. Same rule as a full run."""
    if is_multi_turn_test(test):
        return model_needs([], has_multi_turn=True)
    return model_needs(metric_backends(db, metrics), has_multi_turn=False)


def _prepare_execution(
    db: Session,
    request_data: Dict[str, Any],
    endpoint_id: str,
    organization_id: str,
    user_id: str,
    evaluate_metrics: bool = True,
    current_user: Optional[models.User] = None,
) -> Tuple[ExecutionContext, Any, str, str]:
    """Everything the test reads: the test, its models and its context. Runs in a worker
    thread. Returns (context, test, prompt, expected)."""
    test, test_id, prompt_content, expected_response = _load_test_for_execution(
        db, request_data, organization_id, user_id
    )

    endpoint = _load_endpoint(db, endpoint_id, organization_id, user_id)
    metrics = get_test_metrics(test, db, organization_id, user_id) if evaluate_metrics else []
    needs = _model_needs(db, test, metrics)
    # With the User, the org's own broken model is an error. With only an id it
    # falls back to the deployment default (see resolve_model).
    run_models = build_models(db, current_user or user_id, needs)
    _log_resolved_models(user_id, run_models.evaluation, run_models.execution)

    ctx = prefetch_single_test(
        db,
        test,
        endpoint,
        organization_id,
        user_id,
        run_models,
        metrics,
    )
    # Keeps a new contract, and gives the connection back while the endpoint and the judges
    # are called.
    db.commit()
    return ctx, test, prompt_content, expected_response


def _load_endpoint(
    db: Session, endpoint_id: str, organization_id: str, user_id: str
) -> models.Endpoint:
    """The endpoint, whose project the test runs in when the request names none. Loaded before
    the metrics: reading them moves the session to the test's own project."""
    endpoint = endpoint_crud.get_endpoint(db, endpoint_id, organization_id, user_id)
    if not endpoint:
        raise UserFacingValueError(f"Endpoint {endpoint_id} not found")
    scope = db.info.get("_scope")
    if endpoint.project_id and not (scope and scope.project_id):
        bind_scope_to_session(db, organization_id, user_id, str(endpoint.project_id))
    return endpoint


def _create_inplace_test(
    request_data: Dict[str, Any], organization_id: str, user_id: str, db: Session
) -> Any:
    """
    Create an inline test object with requirement lookup for metrics.

    Looks up the requirement by name to retrieve associated metrics,
    enabling metric evaluation for inline tests.
    """
    from uuid import UUID

    # Look up requirement by name to get metrics
    requirement_name = request_data.get("requirement")
    requirement_obj = None
    if requirement_name:
        requirement_obj = (
            db.query(models.Requirement)
            .filter(
                models.Requirement.name == requirement_name,
                models.Requirement.organization_id == UUID(organization_id),
            )
            .first()
        )
        if not requirement_obj:
            logger.warning(
                f"[InPlaceExecution] Requirement '{requirement_name}' not found - "
                f"metrics will not be available"
            )

    # Create a simple namespace object to hold test data
    class InlineTest:
        def __init__(self):
            self.id = uuid4()
            self.organization_id = organization_id
            self.user_id = user_id
            self.test_metadata: Dict[str, Any] = {}
            self.prompt = request_data.get("prompt")
            self.prompt_id = uuid4() if self.prompt else None
            self.test_configuration = request_data.get("test_configuration")
            # Set requirement as the actual model object (with metrics relationship)
            self.requirement = requirement_obj
            self.topic = request_data.get("topic")
            self.category = request_data.get("category")
            tp = request_data.get("test_parameters")
            self.test_parameters = tp if isinstance(tp, dict) else {}
            # For compatibility, set IDs
            self.requirement_id = requirement_obj.id if requirement_obj else None
            self.topic_id = None
            self.category_id = None

            # For get_test_type, we need test_type attribute
            # Auto-detect test type if not explicitly provided
            test_type_str = request_data.get("test_type")
            if not test_type_str:
                # Auto-detect: if test_configuration has a goal, it's Multi-Turn
                if self.test_configuration and isinstance(self.test_configuration, dict):
                    if self.test_configuration.get("goal"):
                        test_type_str = "Multi-Turn"
                    else:
                        test_type_str = "Single-Turn"
                # If prompt is provided, it's Single-Turn
                elif self.prompt:
                    test_type_str = "Single-Turn"

            if test_type_str:

                class TestType:
                    def __init__(self, value):
                        self.type_value = value

                self.test_type = TestType(test_type_str)
            else:
                # None will default to Single-Turn in get_test_type
                self.test_type = None

    return InlineTest()
