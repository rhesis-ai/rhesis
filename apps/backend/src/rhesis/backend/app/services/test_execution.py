"""
In-place test execution service.

Provides synchronous test execution without worker infrastructure or database persistence.
Reuses existing executor logic but skips all database operations.
"""

import logging
from typing import Any, Dict, Optional, Tuple
from uuid import uuid4

import anyio
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestResultStatus
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.models.test import runs_as_conversation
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
from rhesis.backend.jobs.execution.executors.data import get_test
from rhesis.backend.jobs.execution.executors.metrics import determine_status_from_metrics
from rhesis.backend.jobs.execution.executors.output_providers import LiveOutput
from rhesis.backend.jobs.execution.executors.runners import TestRunner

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
            "prompt_id": Optional[str],
            "execution_time": float,
            "test_output": Dict[str, Any],
            "test_metrics": Optional[Dict[str, Any]],
            "status": str,
            "test_configuration": Optional[Dict[str, Any]]
        }

    Raises:
        ValueError: If test or endpoint not found, or invalid configuration
        ModelNotConfiguredError: If a model the test uses cannot be built
        Exception: If execution fails

    Note:
        The prefetch below runs off the event loop, but the runners this hands
        ``db`` to (``jobs/execution/executors/runners.py``) still query inside
        their own awaits -- metric lookup, endpoint routing, metric evaluation.
        Until those move off the loop too, ``POST /tests/execute`` stays in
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

    execution_time, test_output, metrics_results = await TestRunner().run(
        db=db,
        test=test,
        endpoint_id=endpoint_id,
        organization_id=organization_id,
        user_id=user_id,
        execution_model=execution_model,
        evaluation_model=evaluation_model,
        evaluate_metrics=evaluate_metrics,
        # One attempt: the caller holds an HTTP request open, and retry waits would outlast it.
        output_provider=LiveOutput(execution_model, evaluation_model, invoke_attempts=1),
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
        "prompt_id": str(test.prompt_id) if test.prompt_id else None,
        "execution_time": execution_time,
        "test_output": test_output,
        "test_metrics": test_metrics,
        "status": status,
        "test_configuration": test.test_configuration,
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
        applying = scopes.applying(test, runs_as_conversation(test))
        backends = metric_backends(db, (s.subject for s in applying))
    return model_needs(backends, runs_as_conversation(test), bool(test.simulate))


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
    """The spec columns of a test defined in the request, in either shape."""
    # A request's dump carries every field; an unset one says nothing about the shape.
    sent = {key: value for key, value in request_data.items() if value is not None}
    try:
        spec = spec_from_payload(sent, sent.get("prompt"))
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
            self.prompt = request_data.get("prompt")
            self.prompt_id = uuid4() if self.prompt else None
            self.test_configuration = request_data.get("test_configuration")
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
