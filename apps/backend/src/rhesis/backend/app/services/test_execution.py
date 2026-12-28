"""
In-place test execution service.

One play answered in the request: the test's conversation and, if asked, its metrics judged
on the trace, with no result stored. The same steps as a run's play (``jobs/execution/``).
"""

import logging
import time
from contextlib import ExitStack
from typing import Any, Dict, Optional, Tuple
from uuid import UUID, uuid4

import anyio
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestResultStatus
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud.endpoint import get_endpoint
from rhesis.backend.app.database import scope_project_id
from rhesis.backend.app.error_handlers import UserFacingValueError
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
from rhesis.backend.jobs.execution.conversation import (
    Conversation,
    converse_with_endpoint,
    penelope_agent,
    resolve_contract,
    signal_conversation_done,
)
from rhesis.backend.jobs.execution.evaluation import (
    endpoint_sdk_version,
    evaluator_for,
    judge_test,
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
    test_set: Any = None,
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
        test_set: The set the test is played for; its metrics judge too, as in a run.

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
        test_set,
    )
    logger.info(f"[InPlaceExecution] Executing test {test.id}")

    endpoint = get_endpoint(db, UUID(str(endpoint_id)), organization_id, None)
    if endpoint is None:
        raise UserFacingValueError(f"Endpoint {endpoint_id} not found or not accessible")
    started = time.monotonic()
    conversation = await _converse(
        db, test, endpoint, organization_id, user_id, execution_model, evaluation_model
    )
    execution_time = (time.monotonic() - started) * 1000
    test_output = conversation.output
    metrics_results: Dict[str, Any] = {}
    if evaluate_metrics:
        metrics_results = await _judge(
            db, test, endpoint, conversation, organization_id, user_id, evaluation_model, test_set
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
        "test_output": test_output.dumped(),
        "test_metrics": test_metrics,
        "status": status,
    }


async def play_in_own_session(
    request_data: Dict[str, Any],
    endpoint_id: str,
    organization_id: str,
    user_id: str,
    test_set_id: Optional[str] = None,
    project_id: str = "",
) -> Dict[str, Any]:
    """``execute_test_in_place`` on a tenant session of its own, judged with the set's metrics.

    Concurrent plays can't share one session, so each opens its own.
    """
    from rhesis.backend.app.database import get_db_with_tenant_variables

    def _open():
        with ExitStack() as stack:
            db = stack.enter_context(
                get_db_with_tenant_variables(organization_id, user_id, project_id)
            )
            test_set = db.get(models.TestSet, UUID(str(test_set_id))) if test_set_id else None
            return stack.pop_all(), db, test_set

    # Opening and closing the session touch the database, so both run off the loop.
    session, db, test_set = await anyio.to_thread.run_sync(_open)
    error = None
    try:
        return await execute_test_in_place(
            db, request_data, endpoint_id, organization_id, user_id, test_set=test_set
        )
    except BaseException as e:
        error = e
        raise
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(
                session.__exit__, type(error) if error else None, error, None
            )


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
    from rhesis.backend.app.services.invokers.tracing import persist_deferred_traces

    project_id = str(endpoint.project_id) if endpoint.project_id else None

    async def _resolve_contract():
        return resolve_contract(db, test, user_id, evaluation_model)

    conversation, deferred_traces = await converse_with_endpoint(
        test,
        endpoint,
        load_test_files(db, test.id),
        penelope_agent(execution_model) if test.simulate else None,
        _resolve_contract,
        organization_id=organization_id,
        user_id=user_id,
        project_id=project_id,
        # One attempt: the caller holds an HTTP request open, and retry waits would outlast it.
        invoke_max_attempts=1,
        raise_transient=False,
    )
    persist_deferred_traces(db, deferred_traces)
    output = conversation.output
    signal_conversation_done(db, output, output.trace_id, project_id, organization_id)
    return conversation


async def _judge(
    db: Session,
    test: Any,
    endpoint: Any,
    conversation: Conversation,
    organization_id: str,
    user_id: str,
    evaluation_model: Any,
    test_set: Any = None,
) -> Dict[str, Any]:
    """The test's metrics judged on its trace, by the step a run's play uses."""
    output = conversation.output
    metrics = MetricScopes(db, organization_id, user_id, test_set=test_set).configs(test)
    evaluator = (
        evaluator_for(db, endpoint, organization_id, user_id, evaluation_model) if metrics else None
    )
    return await judge_test(
        evaluator,
        metrics,
        test,
        output,
        organization_id=organization_id,
        project_id=str(endpoint.project_id) if endpoint.project_id else None,
        user_id=user_id,
        in_run=False,
        sdk_version=endpoint_sdk_version(endpoint),
        resolved=conversation.contract,
    )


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
        raise UserFacingValueError(f"Test not found: {test_id}")
    return get_test(db, str(test_id), organization_id)


def _model_needs(
    db: Session,
    test: Any,
    organization_id: str,
    user_id: str,
    evaluate_metrics: bool,
    test_set: Any = None,
) -> RunModelNeeds:
    """Which models this one test uses. Same rule as a full run."""
    backends = []
    if evaluate_metrics and not test.simulate:
        scopes = MetricScopes(db, organization_id, user_id, test_set=test_set)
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
    test_set: Any = None,
) -> Tuple[Any, Any, Any]:
    """Load the test and build the models it uses. Runs in a worker thread.

    Returns (evaluation_model, execution_model, test); a model the test does not use is
    ``None``. Everything here is psycopg work reached from an ``async def`` handler, so it
    must not run on the event loop.
    """
    test = _load_test_for_execution(db, request_data, organization_id, user_id)
    needs = _model_needs(db, test, organization_id, user_id, evaluate_metrics, test_set)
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
            # Judging binds the session to the test's project; without one it would drop the
            # caller's project scope and hide the endpoint.
            self.project_id = scope_project_id(db) or None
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
