"""
In-place test execution service.

One play answered in the request: the test's conversation and, if asked, its metrics judged
on the trace, with no result stored. The same steps as a run's play (``jobs/execution/``).
"""

import logging
import time
from typing import Any, Dict, Optional, Tuple
from uuid import UUID, uuid4

import anyio
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestResultStatus
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud.endpoint import get_endpoint
from rhesis.backend.app.models.topic import topic_name
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.services.metric_scope import MetricScopes
from rhesis.backend.app.services.run_models import (
    RunModelNeeds,
    build_models,
    metric_backends,
    model_needs,
)
from rhesis.backend.app.services.test_spec import (
    EMPTY_SPEC,
    SpecError,
    spec_columns,
    spec_from_payload,
)
from rhesis.backend.app.services.usage import dispatch_accrual
from rhesis.backend.jobs.execution.constants import CONVERSATION_SUMMARY_KEY
from rhesis.backend.jobs.execution.conversation import (
    Conversation,
    penelope_agent,
    resolve_contract,
    run_conversation,
)
from rhesis.backend.jobs.execution.evaluation import (
    a_evaluate_test,
    endpoint_sdk_version,
    evaluator_for,
    unscoreable,
)
from rhesis.backend.jobs.execution.executors.data import get_test, load_test_files
from rhesis.backend.jobs.execution.executors.metrics import determine_status_from_metrics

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
    """
    Execute a test in-place without worker infrastructure or database persistence.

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
        Dictionary matching TestExecuteResponse structure:
        {
            "test_id": str,
            "execution_time": float,
            "test_output": Dict[str, Any],
            "test_metrics": Optional[Dict[str, Any]],
            "status": str,
        }

    Raises:
        ValueError: If test or endpoint not found, or invalid configuration
        ModelNotConfiguredError: If a model the test uses cannot be built
        Exception: If execution fails

    Note:
        The prefetch below runs off the event loop, but the steps after it still query
        ``db`` inside their own awaits -- metric lookup, endpoint routing, metric
        evaluation. Until those move off the loop too, ``POST /tests/execute`` stays in
        ``tests/backend/test_no_sync_db_on_loop.py``'s allowlist.
    """
    # The test lookup and model resolution are the only database work that
    # happens before the first await, so they go to a worker thread in one hop.
    evaluation_model, execution_model, test = await anyio.to_thread.run_sync(
        _prepare_execution,
        db,
        request_data,
        organization_id,
        user_id,
        evaluate_metrics,
        current_user,
    )
    logger.info(f"[InPlaceExecution] Executing test {test.id}")

    endpoint = get_endpoint(db, UUID(str(endpoint_id)), organization_id, None)
    if endpoint is None:
        raise ValueError(f"Endpoint {endpoint_id} not found or not accessible")
    started = time.monotonic()
    conversation = await _converse(
        db, test, endpoint, organization_id, user_id, execution_model, evaluation_model
    )
    execution_time = (time.monotonic() - started) * 1000
    test_output = conversation.output
    metrics_results: Dict[str, Any] = {}
    if evaluate_metrics and not unscoreable(str(test.id), test_output, conversation.scoreable):
        metrics_results = await _judge(
            db, test, endpoint, conversation, organization_id, user_id, evaluation_model
        )

    test_metrics = None
    status = TestResultStatus.ERROR.value
    if evaluate_metrics and metrics_results:
        test_metrics = {"execution_time": execution_time, "metrics": metrics_results}
        status = determine_status_from_metrics(metrics_results)

    # Same unit and timing as a batch run: one test executed, counted once it finishes.
    dispatch_accrual(organization_id, QuotaResource.TEST_EXECUTIONS, 1)
    return {
        "test_id": str(test.id),
        "execution_time": execution_time,
        "test_output": test_output,
        "test_metrics": test_metrics,
        "status": status,
    }


async def _converse(
    db: Session,
    test: Any,
    endpoint: Any,
    organization_id: str,
    user_id: str,
    execution_model: Any,
    evaluation_model: Any,
) -> Conversation:
    """The test's conversation with the endpoint, its spans written as they come."""
    from rhesis.backend.app.services.invokers.tracing import persist_deferred_trace
    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

    target = BackendEndpointTarget(
        endpoint=endpoint,
        organization_id=organization_id,
        user_id=user_id,
        project_id=str(endpoint.project_id) if endpoint.project_id else None,
        # One attempt: the caller holds an HTTP request open, and retry waits would outlast it.
        invoke_max_attempts=1,
        test_parameters=test.test_parameters,
        raise_transient=False,
    )

    async def _resolve_contract():
        return resolve_contract(db, test, user_id, evaluation_model)

    conversation = await run_conversation(
        test,
        target,
        load_test_files(db, test.id),
        penelope_agent(execution_model) if test.simulate else None,
        _resolve_contract,
    )
    for trace in target.deferred_traces:
        persist_deferred_trace(db, trace)
    return conversation


async def _judge(
    db: Session,
    test: Any,
    endpoint: Any,
    conversation: Conversation,
    organization_id: str,
    user_id: str,
    evaluation_model: Any,
) -> Dict[str, Any]:
    """The test's metrics judged on its trace; none when it has no metrics or judging fails."""
    project_id = str(endpoint.project_id) if endpoint.project_id else None
    output = conversation.output
    if CONVERSATION_SUMMARY_KEY in output and project_id and output.get("trace_id"):
        _signal_conversation_complete(output["trace_id"], project_id, organization_id)
    metrics = MetricScopes(db, organization_id, user_id).configs(test)
    if not metrics:
        return {}
    evaluator = evaluator_for(db, endpoint, organization_id, user_id, evaluation_model)
    try:
        return await a_evaluate_test(
            evaluator,
            metrics,
            test,
            output,
            organization_id=organization_id,
            project_id=project_id,
            user_id=user_id,
            in_run=False,
            sdk_version=endpoint_sdk_version(endpoint),
            resolved=conversation.contract,
        )
    except Exception as e:
        logger.warning(f"Error evaluating metrics for test {test.id}: {e}")
        return {}


def _signal_conversation_complete(trace_id: str, project_id: str, organization_id: str) -> None:
    """Judge the conversation's trace metrics now, without the production debounce."""
    try:
        from rhesis.backend.app.services.telemetry.trace_metrics_cache import (
            signal_conversation_complete,
        )

        signal_conversation_complete(trace_id, project_id, organization_id)
    except Exception as e:
        logger.warning(f"Failed to signal conversation complete for trace {trace_id}: {e}")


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
) -> Any:
    """The test to run: a stored one, or one defined in the request."""
    test_id: Optional[str] = request_data.get("test_id")
    if not test_id:
        return _create_inplace_test(request_data, organization_id, user_id, db)
    if not test_crud.get_test(
        db, test_id=test_id, organization_id=organization_id, user_id=user_id
    ):
        raise ValueError(f"Test not found: {test_id}")
    return get_test(db, str(test_id), organization_id)


def _model_needs(
    db: Session, test: Any, organization_id: str, user_id: str, evaluate_metrics: bool
) -> RunModelNeeds:
    """Which models this one test uses. Same rule as a full run."""
    backends = []
    if evaluate_metrics and not test.simulate:
        scopes = MetricScopes(db, organization_id, user_id)
        applying = scopes.applying(test)
        backends = metric_backends(db, (s.subject for s in applying))
    return model_needs(backends, bool(test.simulate))


def _prepare_execution(
    db: Session,
    request_data: Dict[str, Any],
    organization_id: str,
    user_id: str,
    evaluate_metrics: bool = True,
    current_user: Optional[models.User] = None,
) -> Tuple[Any, Any, Any]:
    """Load the test and build the models it uses. Runs in a worker thread.

    Returns (evaluation_model, execution_model, test); a model the test does not use is
    ``None``. Everything here is psycopg work reached from an ``async def`` handler, so it
    must not run on the event loop.
    """
    test = _load_test_for_execution(db, request_data, organization_id, user_id)
    needs = _model_needs(db, test, organization_id, user_id, evaluate_metrics)
    # With the User, the org's own broken model is an error. With only an id it
    # falls back to the deployment default (see resolve_model).
    run_models = build_models(db, current_user or user_id, needs)
    _log_resolved_models(user_id, run_models.evaluation, run_models.execution)
    return run_models.evaluation, run_models.execution, test


def _inline_spec_columns(request_data: Dict[str, Any]) -> Dict[str, Any]:
    """The spec columns of a test defined in the request."""
    # A request's dump carries every field; an unset one says nothing about the shape.
    sent = {key: value for key, value in request_data.items() if value is not None}
    try:
        spec = spec_from_payload(sent)
    except SpecError:
        # The run reports the broken test itself (see jobs/execution/conversation.py).
        spec = None
    return spec_columns(spec or EMPTY_SPEC)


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
            # Set requirement as the actual model object (with metrics relationship)
            self.requirement = requirement_obj
            self.topic = topic_name(request_data.get("topic"))
            tp = request_data.get("test_parameters")
            self.test_parameters = tp if isinstance(tp, dict) else {}
            # For compatibility, set IDs
            self.requirement_id = requirement_obj.id if requirement_obj else None
            self.topic_id = None
            self.test_metadata = None
            self.__dict__.update(_inline_spec_columns(request_data))

    return InlineTest()
