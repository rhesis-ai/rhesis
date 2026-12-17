"""HTTP errors must not be scored by metrics and must resolve to Error status."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from rhesis.backend.app.constants import TestResultStatus
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.services.invokers.common.errors import EndpointInvocationError
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.app.utils.response_extractor import (
    get_http_error_status_code,
    is_http_error_response,
)
from rhesis.backend.jobs.execution.evaluation import unscoreable
from rhesis.backend.jobs.execution.executors.metrics import determine_status_from_metrics
from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget
from rhesis.sdk.spec import ErrorKind
from tests.backend.fixtures.outputs import failed, reply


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


class TestHttpErrorsAreNotJudged:
    """The engine, an in-place run and a re-score ask ``unscoreable`` before judging."""

    def test_an_http_error_is_unscoreable(self):
        http_error = {
            "error": True,
            "error_type": "http_error",
            "status_code": 405,
            "message": "Method Not Allowed",
            "output": "Method Not Allowed",
        }

        assert unscoreable("test-1", reply(http_error)) is True
        assert determine_status_from_metrics({}) == TestResultStatus.ERROR.value

    def test_a_plain_reply_is_scoreable(self):
        assert unscoreable("test-1", reply("hello")) is False

    def test_a_reply_shaped_like_an_error_is_scoreable(self):
        """An endpoint's own response may carry ``status``/``error``; only the invoker's
        ``error_type`` marks a failed call."""
        answer = {"status": "error", "error": "unsupported language", "output": "Sorry"}
        assert unscoreable("test-1", reply(answer)) is False

    def test_a_stored_error_is_unscoreable(self):
        assert unscoreable("test-1", failed("Judging failed", ErrorKind.JUDGING)) is True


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
