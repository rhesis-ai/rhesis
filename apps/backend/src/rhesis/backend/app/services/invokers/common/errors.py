"""Error response handling and domain exceptions for endpoint invokers.

Contains:
- ``ErrorResponseBuilder``: creates standardised ``ErrorResponse`` Pydantic
  objects from invoker code.
- ``EndpointInvocationError``: domain exception replacing ``HTTPException``
  in non-HTTP contexts (Celery workers, SDK) so callers can distinguish
  transient from permanent failures and retry accordingly.
"""

from typing import Any, Dict, Optional

from .schemas import ErrorResponse, RequestDetails

# ---------------------------------------------------------------------------
# ErrorResponseBuilder (existing)
# ---------------------------------------------------------------------------


class ErrorResponseBuilder:
    """Handles creation of standardized error responses."""

    @staticmethod
    def create_error_response(
        error_type: str,
        output_message: str,
        message: str,
        request_details: Optional[Dict] = None,
        **kwargs,
    ) -> ErrorResponse:
        """
        Create standardized error response using Pydantic schema.

        Args:
            error_type: Type of error (e.g., 'network_error', 'http_error')
            output_message: User-facing error message
            message: Technical error message
            request_details: Optional request details for debugging
            **kwargs: Additional fields to include in response

        Returns:
            Typed ErrorResponse object
        """
        request_schema = None
        if request_details:
            if isinstance(request_details, RequestDetails):
                request_schema = request_details
            else:
                request_schema = RequestDetails(**request_details)

        return ErrorResponse(
            output=output_message,
            error_type=error_type,
            message=message,
            request=request_schema,
            **kwargs,
        )

    @staticmethod
    def safe_request_details(local_vars: Dict, connection_type: str = "unknown") -> RequestDetails:
        """
        Safely create request details from local variables using Pydantic schema.

        Args:
            local_vars: Local variables dict (typically from locals())
            connection_type: Connection type (REST, WebSocket, SDK, etc.)

        Returns:
            Typed RequestDetails object
        """
        from .headers import HeaderManager

        project_id = local_vars.get("project_id")
        if project_id is not None:
            project_id = str(project_id)

        return RequestDetails(
            connection_type=connection_type,
            method=local_vars.get("method", "UNKNOWN"),
            url=local_vars.get("url", local_vars.get("uri", "UNKNOWN")),
            headers=HeaderManager.sanitize_headers(local_vars.get("headers", {})),
            body=local_vars.get("request_body", local_vars.get("message_data")),
            project_id=project_id,
            environment=local_vars.get("environment"),
            function_name=local_vars.get("function_name"),
        )


# ---------------------------------------------------------------------------
# Domain exceptions for endpoint invocation
# ---------------------------------------------------------------------------


class EndpointInvocationError(Exception):
    """Raised when an endpoint invocation fails.

    Attributes:
        transient: ``True`` for errors that may succeed on retry
            (rate limits, gateway errors, connection issues).
            ``False`` for permanent failures (bad request, auth,
            not found, application-level errors).
        status_code: HTTP status code when available.
        error_type: Machine-readable error category from the invoker.
        retry_after: Seconds to wait before retrying (from Retry-After
            header or rate-limit response), or ``None``.
        error_response: The originating ``ErrorResponse``, when this was
            raised from one. Carried so a caller that wants to report the
            failure as a result rather than a crash keeps the reason phrase
            and the target's own response body -- ``str(exc)`` alone drops
            both, which is how a 400 used to reach the UI as a bare
            "No response available".
    """

    def __init__(
        self,
        message: str,
        *,
        transient: bool = False,
        status_code: Optional[int] = None,
        error_type: Optional[str] = None,
        retry_after: Optional[float] = None,
        error_response: Optional[Any] = None,
    ):
        super().__init__(message)
        self.message = message
        self.transient = transient
        self.status_code = status_code
        self.error_type = error_type
        self.retry_after = retry_after
        self.error_response = error_response


# ``EndpointService.invoke_endpoint`` wraps *our own* unexpected exceptions in
# ``EndpointInvocationError`` too, tagged with this error_type. It is the discriminator that
# separates "the user's endpoint refused" from "we have a bug", and callers must branch on
# it before attributing a failure to the target or passing the message to the caller.
INTERNAL_ERROR_TYPE = "internal_error"

# The request template could not be rendered for this input (e.g. fromjson on invalid JSON).
TEMPLATE_ERROR_TYPE = "template_error"

# Permanent failures that are genuinely the target's or the endpoint config's, so retrying
# is pointless. Deliberately excludes INTERNAL_ERROR_TYPE: an unexpected exception on our
# side is exactly the sort of thing a second attempt can get past.
PERMANENT_TARGET_ERROR_TYPES = frozenset({"http_error", "validation_error", TEMPLATE_ERROR_TYPE})

_TRANSIENT_STATUS_CODES = frozenset({408, 429, 502, 503, 504})

_TRANSIENT_ERROR_TYPES = frozenset(
    {
        "network_error",
        "websocket_error",
        "timeout_error",
        "connection_error",
        # These two mean the request never reached the SDK: the send failed, or
        # no connection was available. Retrying is the first real delivery, so it
        # is safe whatever the endpoint does. Left permanent, a single blip became
        # a permanently failed test -- invoke_with_retry skipped it, and the engine's
        # recovery pass skipped it too because it reports status="endpoint_error"
        # rather than "failed".
        #
        # ``sdk_timeout`` is deliberately NOT here. A timeout means we stopped
        # waiting, not that the function did not run: the SDK may have completed
        # it and missed the window. Retrying would invoke a stateful endpoint a
        # second time -- a multi-turn agent would replay a turn into a
        # conversation that already advanced -- and we cannot assume an arbitrary
        # user endpoint is idempotent. Genuine timeouts are also rare now that a
        # full Redis pool no longer discards responses.
        #
        # ``sdk_connection_lost`` stays out for the same reason: the call reached
        # the SDK and its connector dropped mid-run, so the function may have run.
        # ``call_timeout`` (a REST or WebSocket call past its deadline) stays out too,
        # since the request reached the target.
        "sdk_send_failed",
        "sdk_disconnected",
    }
)


def classify_error_response(error_response: ErrorResponse) -> EndpointInvocationError:
    """Build an ``EndpointInvocationError`` from an invoker ``ErrorResponse``.

    Inspects ``status_code`` and ``error_type`` to decide whether the
    failure is transient.
    """
    status_code = getattr(error_response, "status_code", None)
    error_type = getattr(error_response, "error_type", None) or ""
    message = getattr(error_response, "output", str(error_response))

    retry_after: Optional[float] = None
    if status_code == 429:
        headers = getattr(error_response, "response_headers", None) or {}
        raw = headers.get("Retry-After") or headers.get("retry-after")
        if raw is not None:
            try:
                retry_after = float(raw)
            except (ValueError, TypeError):
                pass

    transient = (status_code in _TRANSIENT_STATUS_CODES) or (error_type in _TRANSIENT_ERROR_TYPES)

    return EndpointInvocationError(
        message,
        transient=transient,
        status_code=status_code,
        error_type=error_type,
        retry_after=retry_after,
        error_response=error_response,
    )
