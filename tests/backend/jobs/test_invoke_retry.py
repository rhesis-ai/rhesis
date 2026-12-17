"""Tests for async endpoint invocation retry logic."""

import pytest

from rhesis.backend.app.services.invokers.common.errors import (
    EndpointInvocationError,
    classify_error_response,
)
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.jobs.execution.engine.retry import invoke_with_retry

FAST = dict(min_wait=0.001, max_wait=0.01)


class TestEndpointInvocationError:
    def test_transient_flag(self):
        err = EndpointInvocationError("timeout", transient=True, status_code=504)
        assert err.transient is True
        assert err.status_code == 504

    def test_permanent_flag(self):
        err = EndpointInvocationError("bad request", transient=False, status_code=400)
        assert err.transient is False


class TestClassifyErrorResponse:
    def test_429_is_transient(self):
        resp = ErrorResponse(
            output="Rate limited",
            error_type="http_error",
            message="rate limit",
            status_code=429,
            response_headers={"Retry-After": "5"},
        )
        err = classify_error_response(resp)
        assert err.transient is True
        assert err.retry_after == 5.0
        assert err.status_code == 429

    def test_503_is_transient(self):
        resp = ErrorResponse(
            output="Service unavailable",
            error_type="http_error",
            message="unavailable",
            status_code=503,
        )
        err = classify_error_response(resp)
        assert err.transient is True

    def test_400_is_permanent(self):
        resp = ErrorResponse(
            output="Bad request",
            error_type="http_error",
            message="bad input",
            status_code=400,
        )
        err = classify_error_response(resp)
        assert err.transient is False

    def test_network_error_type_is_transient(self):
        resp = ErrorResponse(
            output="Connection refused",
            error_type="network_error",
            message="conn refused",
        )
        err = classify_error_response(resp)
        assert err.transient is True

    def test_timeout_error_type_is_transient(self):
        resp = ErrorResponse(
            output="Timed out",
            error_type="timeout_error",
            message="request timed out",
        )
        err = classify_error_response(resp)
        assert err.transient is True

    @pytest.mark.parametrize(
        "error_type",
        ["sdk_send_failed", "sdk_disconnected"],
    )
    def test_undelivered_sdk_requests_are_transient(self, error_type):
        """Neither reached the SDK, so retrying is the first real delivery.

        Left permanent, one blip became a permanently failed test: the retry
        skipped it and the batch recovery round skipped it too.
        """
        resp = ErrorResponse(
            output="SDK error",
            error_type=error_type,
            message="transport-level failure",
        )
        err = classify_error_response(resp)
        assert err.transient is True
        assert err.error_type == error_type

    def test_sdk_timeout_is_not_retried(self):
        """A timeout means we stopped waiting, not that the function did not run.

        The SDK may have completed the call and missed the window, so retrying
        would invoke a stateful endpoint twice. A multi-turn agent would replay a
        turn into a conversation that has already advanced, and we cannot assume
        an arbitrary user endpoint is idempotent.
        """
        resp = ErrorResponse(
            output="SDK function fn did not finish within 120 seconds.",
            error_type="sdk_timeout",
            message="SDK function fn did not finish within 120 seconds.",
        )
        assert classify_error_response(resp).transient is False

    def test_sdk_connection_lost_is_not_retried(self):
        """The call reached the SDK before its connector dropped, so it may have run."""
        resp = ErrorResponse(
            output="SDK disconnected while the function was running",
            error_type="sdk_connection_lost",
            message="did not reconnect within 90s",
        )
        assert classify_error_response(resp).transient is False

    def test_sdk_function_error_stays_permanent(self):
        """The SDK function itself raising is the target's answer, not transport."""
        resp = ErrorResponse(
            output="SDK function error: rejected by policy",
            error_type="sdk_function_error",
            message="rejected by policy",
        )
        assert classify_error_response(resp).transient is False


class TestInvokeWithRetry:
    @pytest.mark.asyncio
    async def test_success_on_first_attempt(self):
        calls = []

        async def _factory():
            calls.append(1)
            return {"output": "ok"}

        result = await invoke_with_retry(_factory, max_attempts=3, **FAST)
        assert result == {"output": "ok"}
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_retries_transient_then_succeeds(self):
        call_count = 0

        async def _factory():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise EndpointInvocationError(
                    "gateway timeout",
                    transient=True,
                    status_code=504,
                )
            return {"output": "ok"}

        result = await invoke_with_retry(_factory, max_attempts=4, **FAST)
        assert result == {"output": "ok"}
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_permanent_error_not_retried(self):
        calls = []

        async def _factory():
            calls.append(1)
            raise EndpointInvocationError(
                "bad request",
                transient=False,
                status_code=400,
            )

        with pytest.raises(EndpointInvocationError) as exc_info:
            await invoke_with_retry(_factory, max_attempts=4, **FAST)

        assert exc_info.value.transient is False
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_exhausts_retries_on_transient(self):
        calls = []

        async def _factory():
            calls.append(1)
            raise EndpointInvocationError(
                "always fails",
                transient=True,
                status_code=503,
            )

        with pytest.raises(EndpointInvocationError) as exc_info:
            await invoke_with_retry(_factory, max_attempts=3, **FAST)

        assert exc_info.value.transient is True
        assert len(calls) == 3

    @pytest.mark.asyncio
    async def test_error_response_is_classified_and_retried(self):
        call_count = 0

        async def _factory():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return ErrorResponse(
                    output="Rate limited",
                    error_type="http_error",
                    message="rate limit",
                    status_code=429,
                )
            return {"output": "ok"}

        result = await invoke_with_retry(_factory, max_attempts=3, **FAST)
        assert result == {"output": "ok"}
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_permanent_error_response_not_retried(self):
        calls = []

        async def _factory():
            calls.append(1)
            return ErrorResponse(
                output="Bad request",
                error_type="http_error",
                message="invalid json",
                status_code=400,
            )

        with pytest.raises(EndpointInvocationError) as exc_info:
            await invoke_with_retry(_factory, max_attempts=3, **FAST)

        assert exc_info.value.transient is False
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_connection_error_is_retried(self):
        call_count = 0

        async def _factory():
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise ConnectionError("refused")
            return {"output": "ok"}

        result = await invoke_with_retry(_factory, max_attempts=3, **FAST)
        assert result == {"output": "ok"}
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_timeout_error_is_not_retried(self):
        """The call may have done its work; a second try could repeat it."""
        call_count = 0

        async def _factory():
            nonlocal call_count
            call_count += 1
            raise TimeoutError("deadline exceeded")

        with pytest.raises(TimeoutError):
            await invoke_with_retry(_factory, max_attempts=3, **FAST)
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_call_timeout_response_is_not_retried(self):
        calls = []

        async def _factory():
            calls.append(1)
            return ErrorResponse(
                error_type="call_timeout",
                output="api.example.com did not finish within 30 seconds.",
                message="timed out",
            )

        with pytest.raises(EndpointInvocationError) as exc_info:
            await invoke_with_retry(_factory, max_attempts=3, **FAST)
        assert not exc_info.value.transient
        assert len(calls) == 1

    def test_retry_after_is_capped(self):
        """A huge Retry-After waits retry_after_cap, not the header's value."""
        from types import SimpleNamespace

        from rhesis.backend.jobs.execution.engine.retry import _make_wait

        exc = EndpointInvocationError("rate limited", transient=True, retry_after=86400)
        state = SimpleNamespace(outcome=SimpleNamespace(exception=lambda: exc))
        assert _make_wait(1, 30, retry_after_cap=7)(state) == 7
        exc.retry_after = 3
        assert _make_wait(1, 30, retry_after_cap=7)(state) == 3

    @pytest.mark.asyncio
    async def test_value_error_not_retried(self):
        calls = []

        async def _factory():
            calls.append(1)
            raise ValueError("bad input")

        with pytest.raises(ValueError):
            await invoke_with_retry(_factory, max_attempts=3, **FAST)

        assert len(calls) == 1
