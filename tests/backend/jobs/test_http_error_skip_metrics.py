"""HTTP errors must not be scored by metrics and must resolve to Error status."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.app.constants import TestResultStatus
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.services.invokers.common.errors import EndpointInvocationError
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.app.utils.response_extractor import (
    get_http_error_status_code,
    has_http_error_in_result,
    is_http_error_response,
)
from rhesis.backend.jobs.execution.batch.evaluation import evaluate_metrics
from rhesis.backend.jobs.execution.executors.metrics import determine_status_from_metrics
from rhesis.backend.jobs.execution.executors.output_providers import TestOutput
from rhesis.backend.jobs.execution.executors.runners import TestRunner
from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget
from rhesis.sdk.spec import Expect, Simulation, TestSpec, Turn


def _test(spec: TestSpec) -> SimpleNamespace:
    return SimpleNamespace(id="test-1", test_metadata=None, **spec_columns(spec))


def _multi_turn_trace_with_first_http_error(status_code: int = 503) -> dict:
    """Penelope-style trace where the first target message hit an HTTP error."""
    error_details = {
        "error": True,
        "error_type": "http_error",
        "status_code": status_code,
        "message": "Service Unavailable",
        "output": "Service Unavailable",
    }
    tool_content = json.dumps(
        {
            "success": False,
            "output": {},
            "error": "Service Unavailable",
            "metadata": {"error_details": error_details},
        }
    )
    return {
        "history": [
            {
                "turn_number": 1,
                "target_interaction": {
                    "tool_name": "send_message_to_target",
                    "tool_message": {"content": tool_content},
                },
            }
        ],
        "conversation_summary": [],
        "metrics": {"Goal Achievement": {"is_successful": False}},
    }


class TestIsHttpErrorResponse:
    def test_error_type_http_error(self):
        assert is_http_error_response(
            {
                "error": True,
                "error_type": "http_error",
                "status_code": 405,
                "message": "Method Not Allowed",
                "output": "Method Not Allowed",
            }
        )

    def test_error_flag_with_status_ge_400(self):
        assert is_http_error_response(
            {
                "error": True,
                "status_code": 503,
                "message": "Service Unavailable",
                "output": "Service Unavailable",
            }
        )

    def test_error_flag_with_string_status_ge_400(self):
        assert is_http_error_response(
            {
                "error": True,
                "status_code": "405",
                "message": "Method Not Allowed",
                "output": "Method Not Allowed",
            }
        )

    def test_error_response_object(self):
        resp = ErrorResponse(
            output="Not Found",
            error_type="http_error",
            message="404 Not Found",
            status_code=404,
        )
        assert is_http_error_response(resp)

    def test_success_response(self):
        assert not is_http_error_response({"output": "hello", "error": False})

    def test_network_error_without_http_status(self):
        assert not is_http_error_response(
            {
                "error": True,
                "error_type": "network_error",
                "message": "Connection refused",
                "output": "Connection refused",
            }
        )

    def test_empty_result(self):
        assert not is_http_error_response(None)
        assert not is_http_error_response({})


class TestGetHttpErrorStatusCode:
    def test_flat_response(self):
        assert (
            get_http_error_status_code(
                {
                    "error": True,
                    "error_type": "http_error",
                    "status_code": 405,
                }
            )
            == 405
        )

    def test_string_status_code(self):
        assert (
            get_http_error_status_code(
                {
                    "error": True,
                    "status_code": "503",
                }
            )
            == 503
        )

    def test_multi_turn_nested_status_code(self):
        assert get_http_error_status_code(_multi_turn_trace_with_first_http_error(503)) == 503


class TestHasHttpErrorInResult:
    def test_flat_http_error(self):
        assert has_http_error_in_result(
            {
                "error": True,
                "error_type": "http_error",
                "status_code": 405,
                "message": "Method Not Allowed",
                "output": "Method Not Allowed",
            }
        )

    def test_multi_turn_first_message_http_error(self):
        assert has_http_error_in_result(_multi_turn_trace_with_first_http_error(503))

    def test_multi_turn_skips_non_send_message_turns(self):
        """History may lead with other target tools; scan for first send_message."""
        http_err = json.dumps(
            {
                "success": False,
                "output": {},
                "error": "503",
                "metadata": {
                    "error_details": {
                        "error": True,
                        "error_type": "http_error",
                        "status_code": 503,
                        "message": "Service Unavailable",
                        "output": "Service Unavailable",
                    }
                },
            }
        )
        trace = {
            "history": [
                {
                    "turn_number": 1,
                    "target_interaction": {
                        "tool_name": "invoke_api_endpoint",
                        "tool_message": {"content": "{}"},
                    },
                },
                {
                    "turn_number": 2,
                    "target_interaction": {
                        "tool_name": "send_message_to_target",
                        "tool_message": {"content": http_err},
                    },
                },
            ]
        }
        assert has_http_error_in_result(trace)
        assert get_http_error_status_code(trace) == 503

    def test_multi_turn_successful_first_message(self):
        tool_content = json.dumps(
            {
                "success": True,
                "output": {"response": "hello"},
                "error": None,
                "metadata": {},
            }
        )
        trace = {
            "history": [
                {
                    "turn_number": 1,
                    "target_interaction": {
                        "tool_name": "send_message_to_target",
                        "tool_message": {"content": tool_content},
                    },
                }
            ]
        }
        assert not has_http_error_in_result(trace)

    def test_multi_turn_later_turn_http_error_ignored(self):
        ok = json.dumps(
            {
                "success": True,
                "output": {"response": "hello"},
                "error": None,
                "metadata": {},
            }
        )
        http_err = json.dumps(
            {
                "success": False,
                "output": {},
                "error": "503",
                "metadata": {
                    "error_details": {
                        "error": True,
                        "error_type": "http_error",
                        "status_code": 503,
                        "message": "Service Unavailable",
                        "output": "Service Unavailable",
                    }
                },
            }
        )
        trace = {
            "history": [
                {
                    "turn_number": 1,
                    "target_interaction": {
                        "tool_name": "send_message_to_target",
                        "tool_message": {"content": ok},
                    },
                },
                {
                    "turn_number": 2,
                    "target_interaction": {
                        "tool_name": "send_message_to_target",
                        "tool_message": {"content": http_err},
                    },
                },
            ]
        }
        assert not has_http_error_in_result(trace)


class TestRunnerSkipsHttpErrorMetrics:
    @pytest.mark.asyncio
    async def test_skips_metrics_on_http_error(self):
        http_error = {
            "error": True,
            "error_type": "http_error",
            "status_code": 405,
            "message": "Method Not Allowed",
            "output": "Method Not Allowed",
        }
        mock_provider = MagicMock()
        mock_provider.get_output = AsyncMock(
            return_value=TestOutput(response=http_error, execution_time=12.5, source="live")
        )

        evaluate_mock = MagicMock()
        with patch(
            "rhesis.backend.jobs.execution.executors.runners.evaluate_single_turn_metrics",
            evaluate_mock,
        ):
            exec_time, result, metrics = await TestRunner().run(
                db=MagicMock(),
                test=_test(TestSpec(turns=[Turn(input="hello")])),
                endpoint_id="ep-1",
                organization_id="org-1",
                user_id="user-1",
                evaluate_metrics=True,
                output_provider=mock_provider,
            )

        evaluate_mock.assert_not_called()
        assert exec_time == 12.5
        assert result == http_error
        assert metrics == {}
        assert determine_status_from_metrics(metrics) == TestResultStatus.ERROR.value

    @pytest.mark.asyncio
    async def test_skips_metrics_when_first_message_is_http_error(self):
        trace = _multi_turn_trace_with_first_http_error(503)
        mock_provider = MagicMock()
        mock_provider.get_output = AsyncMock(
            return_value=TestOutput(
                response=trace,
                execution_time=42.0,
                source="live",
                metrics={"Goal Achievement": {"is_successful": False}},
            )
        )

        evaluate_mock = MagicMock(return_value={"Extra": {"is_successful": False}})
        with patch(
            "rhesis.backend.jobs.execution.executors.runners.evaluate_multi_turn_metrics",
            evaluate_mock,
        ):
            exec_time, result, metrics = await TestRunner().run(
                db=MagicMock(),
                test=_test(TestSpec(simulation=Simulation(), expect=Expect(goal="Greet"))),
                endpoint_id="ep-1",
                organization_id="org-1",
                user_id="user-1",
                output_provider=mock_provider,
            )

        evaluate_mock.assert_not_called()
        assert exec_time == 42.0
        assert result == trace
        assert metrics == {}
        assert determine_status_from_metrics(metrics) == TestResultStatus.ERROR.value


class TestBatchEvaluateMetricsSkipsHttpError:
    @pytest.mark.asyncio
    async def test_returns_empty_on_http_error(self):
        ctx = MagicMock()
        ctx.metric_configs = [MagicMock()]
        evaluator = MagicMock()
        evaluator.a_evaluate = AsyncMock(return_value={"metric": {"is_successful": False}})

        result = await evaluate_metrics(
            ctx=ctx,
            evaluator=evaluator,
            test=MagicMock(),
            test_id="test-1",
            output={
                "error": True,
                "error_type": "http_error",
                "status_code": 503,
                "message": "Service Unavailable",
                "output": "Service Unavailable",
            },
            prompt_content="hello",
            expected_response="",
            conversational=False,
            penelope_metrics={"goal": {"is_successful": True}},
        )

        evaluator.a_evaluate.assert_not_called()
        assert result == {}

    @pytest.mark.asyncio
    async def test_returns_empty_on_multi_turn_first_message_http_error(self):
        ctx = MagicMock()
        ctx.metric_configs = [MagicMock()]
        evaluator = MagicMock()
        evaluator.a_evaluate = AsyncMock(return_value={"metric": {"is_successful": False}})

        result = await evaluate_metrics(
            ctx=ctx,
            evaluator=evaluator,
            test=MagicMock(),
            test_id="test-1",
            output=_multi_turn_trace_with_first_http_error(405),
            prompt_content="",
            expected_response="",
            conversational=True,
            penelope_metrics={"Goal Achievement": {"is_successful": False}},
        )

        evaluator.a_evaluate.assert_not_called()
        assert result == {}


def _make_backend_endpoint_target(invoke) -> BackendEndpointTarget:
    target = BackendEndpointTarget(
        endpoint=Endpoint(id=uuid4(), name="ep", url="https://x", connection_type="REST"),
        organization_id="org-1",
        user_id="user-1",
        test_execution_context={"test_id": "test-1"},
        invoke_max_attempts=1,
    )
    target.endpoint_service = MagicMock()
    target.endpoint_service.invoke_endpoint = invoke
    return target


class TestBackendEndpointTargetPreservesHttpError:
    @pytest.mark.asyncio
    async def test_async_preserves_endpoint_invocation_error_details(self):
        error = EndpointInvocationError(
            "Method Not Allowed",
            transient=False,
            status_code=405,
            error_type="http_error",
        )
        target = _make_backend_endpoint_target(AsyncMock(side_effect=error))

        response = await target.a_send_message("hello")

        assert response.success is False
        assert response.metadata["error_details"]["error_type"] == "http_error"
        assert response.metadata["error_details"]["status_code"] == 405
        assert is_http_error_response(response.metadata["error_details"])

    @pytest.mark.asyncio
    async def test_async_treats_error_shaped_dict_as_failure(self):
        error_dict = {
            "error": True,
            "error_type": "http_error",
            "status_code": 503,
            "message": "Service Unavailable",
            "output": "Service Unavailable",
        }

        target = _make_backend_endpoint_target(AsyncMock(return_value=error_dict))

        response = await target.a_send_message("hello")

        assert response.success is False
        assert response.metadata["error_details"]["status_code"] == 503
        assert is_http_error_response(response.metadata["error_details"])
