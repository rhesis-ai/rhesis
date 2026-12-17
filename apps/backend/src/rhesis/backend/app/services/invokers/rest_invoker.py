import asyncio
import json
import logging
import threading
from typing import Any, Dict, Union

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.enums import EndpointConnectionType
from rhesis.backend.app.services.invokers.base import BaseEndpointInvoker
from rhesis.backend.app.services.invokers.common.connection_errors import (
    describe_connection_error,
    url_host,
)
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.app.services.invokers.common.timeouts import (
    CALL_TIMEOUT_ERROR_TYPE,
    call_timeout,
    call_timeout_message,
    default_call_timeout,
)
from rhesis.backend.app.services.invokers.templating.filters import TemplateInputError
from rhesis.backend.app.utils.redact import mask_secret
from rhesis.backend.app.utils.ssrf_http_client import (
    BLOCKED_TARGET_MESSAGE,
    SSRFError,
    guarded_async_client,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Thread-local HTTP client
# ---------------------------------------------------------------------------
# In the execution engine each Celery worker thread runs its own event loop
# (see jobs/execution/shared.py:_thread_local).  httpx.AsyncClient is tied to the
# event loop it is first used on, so one client per thread is both correct
# and optimal — connections are pooled across all tests executing in the same
# worker thread (i.e. the same run), avoiding the TCP handshake overhead of
# creating a fresh client per invocation.
_tls = threading.local()
_DEFAULT_HTTP_TIMEOUT = default_call_timeout(EndpointConnectionType.REST)

# The request reached the API, so it may be doing the work: a timeout here is not retried.
# Connect and pool timeouts never reached it and stay ordinary (retryable) network errors.
_SENT_REQUEST_TIMEOUTS = (TimeoutError, httpx.ReadTimeout, httpx.WriteTimeout)

# Connecting gets a short share of the deadline, so a host that drops the attempt fails
# as a retryable ConnectTimeout before the call's own deadline can fire.
_CONNECT_TIMEOUT_LIMIT = 10.0


def _http_timeout(call_seconds: float) -> httpx.Timeout:
    connect = min(_CONNECT_TIMEOUT_LIMIT, call_seconds / 2)
    return httpx.Timeout(call_seconds, connect=connect, pool=connect)


def _network_error_message(endpoint: Endpoint, exc: Exception) -> str:
    return f"Could not reach {url_host(endpoint.url)}: {describe_connection_error(exc)}."


# The event loop holds only a weak reference to a running task. The close below is
# fire-and-forget, so without a reference here it can be collected before the socket
# is actually released — the very thing this shutdown path exists to avoid.
_closing_tasks: set = set()


def _get_http_client() -> httpx.AsyncClient:
    """Return the thread-local AsyncClient, creating it on first access."""
    import asyncio as _asyncio

    client: httpx.AsyncClient | None = getattr(_tls, "http_client", None)
    try:
        current_loop = _asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    stored_loop = getattr(_tls, "http_client_loop", None)

    if client is None or client.is_closed or stored_loop is not current_loop:
        if client is not None and not client.is_closed and current_loop is not None:
            try:
                current_loop.create_task(client.aclose())
            except Exception:
                pass
        client = guarded_async_client(timeout=_DEFAULT_HTTP_TIMEOUT)
        _tls.http_client = client
        _tls.http_client_loop = current_loop
    return client


def _close_thread_local_client() -> None:
    """Close the thread-local AsyncClient if one exists.

    Called from the Celery worker-shutdown signal so sockets are released
    cleanly rather than relying on process-exit garbage collection.
    """
    client: httpx.AsyncClient | None = getattr(_tls, "http_client", None)
    if client is not None and not client.is_closed:
        import asyncio

        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                task = loop.create_task(client.aclose())
                _closing_tasks.add(task)
                task.add_done_callback(_closing_tasks.discard)
            else:
                loop.run_until_complete(client.aclose())
        except Exception:
            pass
        finally:
            _tls.http_client = None
            _tls.http_client_loop = None


class RestEndpointInvoker(BaseEndpointInvoker):
    """REST endpoint invoker with support for different auth types."""

    async def invoke(
        self,
        db=None,
        endpoint=None,
        input_data=None,
        *,
        test_execution_context=None,
        trace_id=None,
    ) -> Union[Dict[str, Any], ErrorResponse]:
        # Backward-compat: callers that pass positional args build a temporary context.
        if db is not None or endpoint is not None:
            from rhesis.backend.app.services.invokers.context import InvocationContext

            self.context = InvocationContext(
                db=db,
                endpoint=endpoint,
                input_data=input_data or {},
                test_execution_context=test_execution_context,
                trace_id=trace_id,
            )
        db = self.context.db
        endpoint = self.context.endpoint
        input_data = self.context.input_data
        test_execution_context = self.context.test_execution_context
        trace_id = self.context.trace_id
        """
        Invoke the REST endpoint with proper authentication.

        Args:
            db: Database session
            endpoint: The endpoint to invoke
            input_data: Input data
            test_execution_context: Optional test context (not used by REST invoker,
                                   handled by executor's manual tracing wrapper)
        """
        try:
            # Prepare request components
            method, headers, request_body, url, conversation_id = self._prepare_request(
                db, endpoint, input_data
            )

            # One deadline for the whole call; httpx's own timeout is per socket operation.
            timeout = call_timeout(endpoint)
            try:
                async with asyncio.timeout(timeout):
                    response = await self._async_request(
                        method, url, headers, request_body, timeout=_http_timeout(timeout)
                    )
            except _SENT_REQUEST_TIMEOUTS:
                message = call_timeout_message(url_host(endpoint.url), timeout)
                return self._create_error_response(
                    error_type=CALL_TIMEOUT_ERROR_TYPE,
                    output_message=message,
                    message=message,
                    request_details=self._create_request_details(
                        method, url, headers, request_body
                    ),
                )

            # Log response summary
            logger.debug(f"Response received: {response.status_code}")

            # Handle different response scenarios
            if response.status_code >= 400:
                return self._handle_http_error(response, method, url, headers, request_body)

            return self._handle_successful_response(
                response,
                endpoint,
                method,
                url,
                headers,
                request_body,
                conversation_id,
            )

        except (httpx.HTTPError, httpx.InvalidURL) as e:
            message = _network_error_message(endpoint, e)
            return self._create_error_response(
                error_type="network_error",
                output_message=message,
                message=message,
                request_details=self._safe_request_details(locals(), "REST"),
            )
        except SSRFError:
            message = f"Could not reach {url_host(endpoint.url)}: {BLOCKED_TARGET_MESSAGE}."
            return self._create_error_response(
                error_type="network_error",
                output_message=message,
                message=message,
                request_details=self._safe_request_details(locals(), "REST"),
            )
        except TemplateInputError as e:
            return self._template_error_response(e, self._safe_request_details(locals(), "REST"))
        except (ValueError, json.JSONDecodeError) as e:
            # Handle JSON parsing errors specifically
            logger.error(f"JSON parsing error: {str(e)}")
            return self._create_error_response(
                error_type="json_parsing_error",
                output_message=(f"Failed to parse JSON response: {str(e)}"),
                message=f"Failed to parse JSON response: {str(e)}",
                request_details=self._safe_request_details(locals(), "REST"),
            )
        except HTTPException:
            # Re-raise HTTPExceptions (configuration errors)
            raise
        except Exception as e:
            # Not the endpoint's failure but ours, so the reason stays in the log:
            # a SQLAlchemy error here stringifies to the statement and its params.
            logger.exception("Unexpected error invoking REST endpoint: %s", type(e).__name__)
            return self._create_error_response(
                error_type="unexpected_error",
                output_message="Failed to invoke endpoint due to an internal error.",
                message="Failed to invoke endpoint due to an internal error.",
                request_details=self._safe_request_details(locals(), "REST"),
            )

    def _prepare_request(
        self, db: Session, endpoint: Endpoint, input_data: Dict[str, Any]
    ) -> tuple:
        """Prepare all request components."""
        logger.debug(f"Invoking endpoint: {endpoint.name}")

        # Get method and validate
        method = (endpoint.method or "POST").upper()
        supported_methods = {"GET", "POST", "PUT", "DELETE"}
        if method not in supported_methods:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported HTTP method: {method}",
            )

        # Prepare template context with conversation tracking
        template_context, conversation_field = self._prepare_conversation_context(
            endpoint, input_data
        )

        # Prepare headers and body
        headers = self._prepare_headers(db, endpoint, input_data)
        request_body = self.template_renderer.render(
            endpoint.request_mapping or {}, template_context
        )

        # Unwrap __body__ — used when the template string isn't valid JSON on its own
        # (e.g. it contains Jinja expressions that produce JSON fragments inline).
        # After Jinja rendering the result should be a valid JSON document; parse it
        # back so _async_request can send it as json= rather than a quoted string.
        if isinstance(request_body, dict) and list(request_body.keys()) == ["__body__"]:
            raw = request_body["__body__"]
            if isinstance(raw, str):
                try:
                    request_body = json.loads(raw)
                except (json.JSONDecodeError, ValueError):
                    request_body = raw
            else:
                request_body = raw

        # Strip reserved meta keys (e.g. system_prompt) from the wire body
        self._strip_meta_keys(request_body)

        # Extract conversation ID from rendered body
        conversation_id = None
        if isinstance(request_body, dict):
            conversation_id = self._extract_conversation_id(
                request_body, input_data, conversation_field
            )

        # Build URL
        url = endpoint.url + (endpoint.endpoint_path or "")
        logger.debug(f"Making {method} request to: {url}")

        return method, headers, request_body, url, conversation_id

    def _create_request_details(self, method: str, url: str, headers: Dict, body: Any) -> Dict:
        """Request details for results and errors: headers sanitized, the auth token masked."""
        secret = getattr(self, "_request_secret", None)
        return {
            "connection_type": "REST",
            "method": method,
            "url": mask_secret(url, secret),
            "headers": mask_secret(self._sanitize_headers(headers), secret),
            "body": mask_secret(body, secret),
        }

    def _safe_request_details(self, local_vars: Dict, connection_type: str = "unknown"):
        """Error-path request details, with the auth token masked like the success path."""
        details = super()._safe_request_details(local_vars, connection_type)
        secret = getattr(self, "_request_secret", None)
        if not secret:
            return details
        return details.model_copy(
            update={
                "url": mask_secret(details.url, secret),
                "headers": mask_secret(details.headers, secret),
                "body": mask_secret(details.body, secret),
            }
        )

    def _handle_http_error(
        self,
        response: httpx.Response,
        method: str,
        url: str,
        headers: Dict,
        request_body: Any,
    ) -> Dict:
        """Handle HTTP error responses."""
        reason = response.reason_phrase
        logger.error(f"HTTP {response.status_code} error from {url}: {reason}")

        error_output = f"HTTP {response.status_code} error from endpoint: {reason}"
        if response.text:
            error_output += f". Response content: {response.text}"

        return self._create_error_response(
            error_type="http_error",
            output_message=error_output,
            message=f"HTTP {response.status_code} error from endpoint",
            request_details=self._create_request_details(method, url, headers, request_body),
            status_code=response.status_code,
            reason=reason,
            response_headers=self._sanitize_headers(dict(response.headers)),
            response_content=response.text,
        )

    def _handle_successful_response(
        self,
        response: httpx.Response,
        endpoint: Endpoint,
        method: str,
        url: str,
        headers: Dict,
        request_body: Any,
        conversation_id: str | None = None,
    ) -> Dict:
        """Handle successful response with JSON parsing."""
        try:
            response_data = response.json()

            mapped_response = self.response_mapper.map_response(
                response_data, endpoint.response_mapping or {}
            )

            # Add conversation tracking field to response if configured and available
            conversation_field = self._detect_conversation_field(endpoint)
            if conversation_field:
                # Use extracted value from mapped response, or fall back to input value
                if conversation_field in mapped_response:
                    logger.debug(
                        f"Conversation field {conversation_field} already in mapped response"
                    )
                elif conversation_id:
                    mapped_response[conversation_field] = conversation_id
                    logger.debug(f"Added {conversation_field} to response: {conversation_id}")

            # Keep the full API response for display
            try:
                raw_copy = json.loads(json.dumps(response_data))
                mapped_response["raw_response"] = raw_copy
            except (TypeError, ValueError):
                mapped_response["raw_response"] = None

            # Include the actual rendered request for the frontend preview
            mapped_response["raw_request"] = self._create_request_details(
                method, url, headers, request_body
            )

            for field in ("error", "status", "message"):
                if field in response_data and field not in mapped_response:
                    mapped_response[field] = response_data[field]

            return mapped_response
        except json.JSONDecodeError as json_error:
            logger.error(f"JSON parsing error from {url}: {str(json_error)}")

            # Create error response
            error_message = (
                "Empty response received from endpoint"
                if not response.text
                else "Invalid JSON response from endpoint"
            )
            error_output = f"{error_message} (status: {response.status_code})"
            if response.text:
                error_output += f". Response content: {response.text}"

            return self._create_error_response(
                error_type="json_parsing_error",
                output_message=error_output,
                message=f"{error_message} (status: {response.status_code})",
                request_details=self._create_request_details(method, url, headers, request_body),
                status_code=response.status_code,
                response_headers=self._sanitize_headers(dict(response.headers)),
                response_content=response.text,
                response_content_length=len(response.text) if response.text else 0,
                json_error=str(json_error),
            )

    def _prepare_headers(
        self, db: Session, endpoint: Endpoint, input_data: Dict[str, Any] | None = None
    ) -> Dict[str, str]:
        """Prepare request headers with proper authentication and context injection."""
        self._request_secret = None
        headers = (endpoint.request_headers or {}).copy()

        # Ensure Content-Type is set
        if "Content-Type" not in headers:
            headers["Content-Type"] = "application/json"

        # Add auth_token if auth is configured (legacy auth_token placeholder support)
        # If no auth_type is set but auth_token exists, assume bearer token
        if endpoint.auth_type or endpoint.auth_token:
            auth_token = self._get_valid_token(db, endpoint)
            # Masked wherever this request is recorded.
            self._request_secret = auth_token

            # Automatically add Authorization header only if the token is not
            # already referenced in any custom header (e.g. x-goog-api-key).
            token_already_placed = any(
                "auth_token" in str(v) or (auth_token and auth_token in str(v))
                for v in headers.values()
            )
            if "Authorization" not in headers and not token_already_placed and auth_token:
                headers["Authorization"] = f"Bearer {auth_token}"
        else:
            auth_token = ""

        # Prepare context for rendering
        template_context = input_data.copy() if input_data else {}
        template_context["auth_token"] = auth_token

        # Render headers
        rendered_headers = {}
        for key, value in headers.items():
            if isinstance(value, str):
                # Legacy replacements first
                if "{API_KEY}" in value:
                    value = value.replace("{API_KEY}", auth_token or "")
                if "{auth_token}" in value:
                    value = value.replace("{auth_token}", auth_token or "")

                # Jinja rendering (handles {{ auth_token }}, {{ experiment_parameters.* }})
                rendered_headers[key] = str(self.template_renderer.render(value, template_context))
            else:
                rendered_headers[key] = value

        headers = rendered_headers

        # Inject context headers using shared base method
        self._inject_context_headers(headers, input_data)

        return headers

    async def _async_request(
        self,
        method: str,
        url: str,
        headers: Dict[str, str],
        body: Any,
        *,
        timeout: httpx.Timeout | float | None = None,
    ) -> httpx.Response:
        """Make one async HTTP request, never retried here.

        Retries belong to the caller (``invoke_with_retry`` in test runs), so the attempts
        don't multiply. Uses the thread-local AsyncClient so TCP connections are pooled
        across all tests in the same worker-thread batch.
        """
        client = _get_http_client()
        kw: Dict[str, Any] = {"headers": headers}
        if timeout is not None:
            kw["timeout"] = timeout
        if method == "GET":
            return await client.get(url, params=body, **kw)
        elif method == "POST":
            return await client.post(url, json=body, **kw)
        elif method == "PUT":
            return await client.put(url, json=body, **kw)
        elif method == "DELETE":
            return await client.delete(url, json=body, **kw)
        else:
            raise ValueError(f"Unsupported HTTP method: {method}")
