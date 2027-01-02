"""Stand-ins for running one test without a database, an endpoint or a model."""

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

from rhesis.backend.app.services.test_interpretation import ContractResolution
from rhesis.backend.jobs.enums import TestType
from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.sdk.metrics import MetricConfig

TEST_ID = "3a51f7ae-f7b2-4ff4-8454-9e8f4826afa1"
GOAL_JUDGE = "GoalAchievementJudge"
NO_CONTRACT = ContractResolution(None, True)
CONVERSATION = {
    "conversation_summary": [{"penelope_message": "Book a flight", "target_response": "Booked"}]
}


def make_context(**overrides: Any) -> ExecutionContext:
    """A run's context, with retries that don't wait."""
    values: Dict[str, Any] = dict(
        test_config=SimpleNamespace(id="config-1", attributes={}),
        test_run=SimpleNamespace(id="run-1", attributes={}),
        test_set=None,
        endpoint=SimpleNamespace(id="endpoint-1", project_id="project-1", environment=None),
        organization_id="org-1",
        user_id="user-1",
        tests_with_files=set(),
        invoke_retry_min_wait=0,
        invoke_retry_max_wait=0,
    )
    return ExecutionContext(**{**values, **overrides})


def _test(test_type: TestType, config: Optional[Dict[str, Any]], **fields: Any) -> Any:
    return SimpleNamespace(
        **{
            "id": TEST_ID,
            "test_type": SimpleNamespace(type_value=test_type.value),
            "test_configuration": config,
            "test_metadata": None,
            "test_parameters": None,
            "category": None,
            **fields,
        }
    )


def single_turn_test(**fields: Any) -> Any:
    return _test(TestType.SINGLE_TURN, None, **fields)


def multi_turn_test(config: Optional[Dict[str, Any]] = None, **fields: Any) -> Any:
    return _test(
        TestType.MULTI_TURN, {"goal": "Book a flight"} if config is None else config, **fields
    )


def metric(name: str = "Accuracy", class_name: str = "Judge", **fields: Any) -> MetricConfig:
    return MetricConfig(name=name, class_name=class_name, backend="rhesis", **fields)


def make_evaluator(results: Optional[Dict[str, Any]] = None, error: Any = None) -> MagicMock:
    return MagicMock(a_evaluate=AsyncMock(return_value=results or {}, side_effect=error))


@contextmanager
def endpoint_answers(*answers: Any) -> Iterator[AsyncMock]:
    """Make the endpoint give each of *answers* in turn; yields the mocked call."""
    service = MagicMock(invoke_endpoint=AsyncMock(side_effect=list(answers)))
    with patch("rhesis.backend.app.dependencies.get_endpoint_service", return_value=service):
        yield service.invoke_endpoint


def make_penelope(conversation: Dict[str, Any], metrics: Optional[Dict[str, Any]] = None) -> Any:
    """An agent whose conversation with the endpoint went like *conversation*."""
    result = MagicMock()
    result.model_dump.return_value = {**conversation, "metrics": metrics or {}}
    return MagicMock(a_execute_test=AsyncMock(return_value=result))


@contextmanager
def penelope_target(
    version: Any = None, trace_id: Optional[str] = None, traces: Optional[List[Any]] = None
) -> Iterator[MagicMock]:
    """Replace the target Penelope talks to; yields its class."""
    with patch("rhesis.backend.jobs.execution.penelope_target.BackendEndpointTarget") as target:
        target.return_value.reported_version_info = version
        target.return_value.conversation_trace_id = trace_id
        target.return_value._deferred_traces = traces or []
        yield target
