"""HTTP errors must not be scored by metrics and must resolve to Error status."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.app.constants import TestResultStatus
from rhesis.backend.app.services.invokers.common.errors import EndpointInvocationError
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.app.utils.response_extractor import (
    get_http_error_status_code,
    has_http_error_in_result,
    is_http_error_response,
)
from rhesis.backend.jobs.execution.batch.evaluation import score
from rhesis.backend.jobs.execution.batch.invocation import get_output
from rhesis.backend.jobs.execution.executors.metrics import determine_status_from_metrics
from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget
from tests.backend.jobs.execution_doubles import (
    NO_CONTRACT,
    TEST_ID,
    endpoint_answers,
    make_context,
    make_evaluator,
    make_penelope,
    metric,
    multi_turn_test,
    penelope_target,
    single_turn_test,
)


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


class TestAnHttpErrorIsNotScored:
    """A rejected call is not an answer, so the result is an Error and not a Fail."""

    async def _metrics(self, test, output):
        evaluator = make_evaluator({"Accuracy": {"is_successful": False}})
        ctx = make_context(metric_configs=[metric()])
        results = await score(ctx, evaluator, test, TEST_ID, output)
        evaluator.a_evaluate.assert_not_called()
        return results

    async def test_single_turn(self):
        test = single_turn_test()
        rejected = ErrorResponse(
            error_type="http_error",
            output="Method Not Allowed",
            message="Method Not Allowed",
            status_code=405,
        )
        with endpoint_answers(rejected):
            output = await get_output(make_context(), test, TEST_ID)

        assert output.response["status_code"] == 405
        assert output.endpoint_failure["status_code"] == 405
        metrics = await self._metrics(test, output)
        assert metrics == {}
        assert determine_status_from_metrics(metrics) == TestResultStatus.ERROR.value

    async def test_first_message_of_a_conversation(self):
        test = multi_turn_test()
        trace = _multi_turn_trace_with_first_http_error(503)
        penelope = make_penelope(trace, trace.pop("metrics"))
        ctx = make_context(contracts={TEST_ID: NO_CONTRACT})
        with penelope_target():
            output = await get_output(ctx, test, TEST_ID, penelope_agent=penelope)

        assert output.response == trace
        assert output.endpoint_failure["status_code"] == 503
        # Penelope's own verdict on the goal goes too.
        assert await self._metrics(test, output) == {}


def _make_backend_endpoint_target() -> BackendEndpointTarget:
    """Minimal BackendEndpointTarget for unit tests (avoids full __init__)."""
    target = BackendEndpointTarget.__new__(BackendEndpointTarget)
    target.endpoint_id = "ep-1"
    target.organization_id = "org-1"
    target.user_id = "user-1"
    target.project_id = None
    target.test_execution_context = {"test_id": "test-1"}
    target.params = None
    target.test_parameters = None
    target._endpoint = MagicMock()
    target._current_trace_id = None
    target._deferred_traces = []
    target._invoke_max_attempts = 1
    target._invoke_retry_min_wait = 0.01
    target._invoke_retry_max_wait = 0.01
    target.endpoint_service = MagicMock()
    return target


class TestBackendEndpointTargetPreservesHttpError:
    @pytest.mark.asyncio
    async def test_async_preserves_endpoint_invocation_error_details(self):
        target = _make_backend_endpoint_target()
        error = EndpointInvocationError(
            "Method Not Allowed",
            transient=False,
            status_code=405,
            error_type="http_error",
        )

        with patch(
            "rhesis.backend.jobs.execution.batch.retry.invoke_with_retry",
            AsyncMock(side_effect=error),
        ):
            response = await target.a_send_message("hello")

        assert response.success is False
        assert response.metadata["error_details"]["error_type"] == "http_error"
        assert response.metadata["error_details"]["status_code"] == 405
        assert is_http_error_response(response.metadata["error_details"])

    @pytest.mark.asyncio
    async def test_async_treats_error_shaped_dict_as_failure(self):
        target = _make_backend_endpoint_target()
        error_dict = {
            "error": True,
            "error_type": "http_error",
            "status_code": 503,
            "message": "Service Unavailable",
            "output": "Service Unavailable",
        }

        with patch(
            "rhesis.backend.jobs.execution.batch.retry.invoke_with_retry",
            AsyncMock(return_value=error_dict),
        ):
            response = await target.a_send_message("hello")

        assert response.success is False
        assert response.metadata["error_details"]["status_code"] == 503
        assert is_http_error_response(response.metadata["error_details"])
