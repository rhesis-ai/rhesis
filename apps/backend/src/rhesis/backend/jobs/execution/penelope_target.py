"""The endpoint a test talks to: its written messages, and Penelope's when it simulates."""

import asyncio
import logging
import uuid
from typing import Any, Coroutine, Dict, List, Optional, TypeVar

from rhesis.backend.app.dependencies import get_endpoint_service
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.services.endpoint.result_processing import process_endpoint_result
from rhesis.backend.app.services.invokers.common.errors import EndpointInvocationError
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.app.services.invokers.conversation import (
    ConversationTracker,
    conversation_scope,
    get_conversation_store,
)
from rhesis.backend.app.services.invokers.tracing import (
    DeferredConversationLink,
    DeferredTraceData,
    generate_trace_id,
    given_turn_trace,
    persist_deferred_trace,
    pop_deferred_trace,
)
from rhesis.backend.app.services.test_output import exchange_of, storable, user_message
from rhesis.backend.app.usage_attribution import with_usage_attribution
from rhesis.backend.app.utils.response_extractor import as_response_dict, is_endpoint_failure
from rhesis.backend.jobs.execution.engine.limits import (
    DEFAULT_INVOKE_MAX_ATTEMPTS,
    DEFAULT_INVOKE_RETRY_MAX_WAIT,
    DEFAULT_INVOKE_RETRY_MIN_WAIT,
)
from rhesis.backend.jobs.execution.engine.retry import invoke_with_retry
from rhesis.penelope.conversation import extract_conversation_id
from rhesis.penelope.targets.base import Target, TargetResponse
from rhesis.sdk.spec import EndpointFailure, MessageRole, MessageSource, OutputMessage

logger = logging.getLogger(__name__)

T = TypeVar("T")


def run_async(coro: Coroutine[Any, Any, T]) -> T:
    """
    Run async coroutine in sync context, handling existing event loops.

    If an event loop is running (e.g., Celery), uses a thread pool.
    Otherwise, runs directly with asyncio.run().

    Args:
        coro: Coroutine to execute

    Returns:
        Result of the coroutine
    """
    try:
        asyncio.get_running_loop()
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor() as pool:
            # with_usage_attribution: a plain submit() drops contextvars, so
            # Penelope's LLM calls would emit usage with no org bound.
            return pool.submit(with_usage_attribution(asyncio.run), coro).result()
    except RuntimeError:
        return asyncio.run(coro)


class BackendEndpointTarget(Target):
    """A Rhesis endpoint as one test's conversation partner.

    The executor sends the test's written messages through it, Penelope continues through
    it, so every exchange shares one session, one trace and one running place (stamped as
    ``rhesis.turn.index``). Works without a database session: traces are collected in memory
    and written by the caller.
    """

    def __init__(
        self,
        endpoint: Endpoint,
        organization_id: str,
        user_id: Optional[str] = None,
        project_id: Optional[str] = None,
        test_execution_context: Optional[Dict[str, Any]] = None,
        invoke_max_attempts: int = DEFAULT_INVOKE_MAX_ATTEMPTS,
        invoke_retry_min_wait: float = DEFAULT_INVOKE_RETRY_MIN_WAIT,
        invoke_retry_max_wait: float = DEFAULT_INVOKE_RETRY_MAX_WAIT,
        params: Optional[Dict[str, Any]] = None,
        test_parameters: Optional[Dict[str, Any]] = None,
        raise_transient: bool = True,
        trace_db: Optional[Any] = None,
    ):
        self._endpoint = endpoint
        self.endpoint_id = str(endpoint.id)
        self.organization_id = organization_id
        self.user_id = user_id
        self.project_id = project_id
        self.test_execution_context = test_execution_context
        self.endpoint_service = get_endpoint_service()
        self._invoke_max_attempts = invoke_max_attempts
        self._invoke_retry_min_wait = invoke_retry_min_wait
        self._invoke_retry_max_wait = invoke_retry_max_wait
        self.params = params or {}
        self.test_parameters = test_parameters or {}
        # Batch runs retry a transient failure in recovery rounds; other callers keep it.
        self._raise_transient = raise_transient
        # With a session, each exchange's trace is written as it comes instead of collected.
        self._trace_db = trace_db

        self.deferred_traces: list = []
        self.trace_id: Optional[str] = None
        self.conversation_id: Optional[str] = None
        # The next user message's place in the test.
        self.place = 0
        # First version the endpoint reported across the conversation.
        self.reported_version_info: Optional[Dict[str, Any]] = None
        # Every message as it ran, in order, and the files the endpoint sent back.
        self.messages: List[OutputMessage] = []
        self.output_files: List[Dict[str, Any]] = []

    @property
    def target_type(self) -> str:
        """Type identifier for this target."""
        return "backend_endpoint"

    @property
    def target_id(self) -> str:
        """Unique identifier for this target instance."""
        return self.endpoint_id

    @property
    def description(self) -> str:
        """Human-readable description of the target."""
        return f"Backend Endpoint: {self._endpoint.name} ({self._endpoint.url or 'N/A'})"

    @property
    def takes_history(self) -> bool:
        """Whether the endpoint is handed the message history, so written history can reach
        it."""
        return ConversationTracker.detect_stateless_mode(self._endpoint)

    def validate_configuration(self) -> tuple[bool, Optional[str]]:
        return True, None

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_message(message: str) -> Optional["TargetResponse"]:
        """Return an error TargetResponse if the message is invalid, else None."""
        if not message or not message.strip():
            return TargetResponse(success=False, content="", error="Message cannot be empty")
        if len(message) > 10000:
            return TargetResponse(
                success=False,
                content="",
                error="Message too long (max 10000 characters)",
            )
        return None

    def _extract_response_metadata(self, response_data: Dict[str, Any]) -> Dict[str, Any]:
        """Extract optional fields (metadata, context, tool_calls, version_info), and keep the
        first version the endpoint reports."""
        metadata: Dict[str, Any] = {}
        if response_data.get("metadata") is not None:
            metadata["endpoint_metadata"] = response_data["metadata"]
        if response_data.get("context"):
            metadata["context"] = response_data["context"]
        if response_data.get("tool_calls"):
            metadata["tool_calls"] = response_data["tool_calls"]

        version_info = response_data.get("version_info")
        if isinstance(version_info, dict) and version_info:
            metadata["version_info"] = version_info
            if self.reported_version_info is None:
                self.reported_version_info = version_info
        return metadata

    def _turn_context(self, source: MessageSource) -> Optional[Dict[str, Any]]:
        """The test context for the next exchange, stamped with its place and source (the
        ``rhesis.turn.*`` span attributes keep their names)."""
        if not self.test_execution_context:
            return None
        return {
            **self.test_execution_context,
            "turn_index": self.place,
            "turn_source": source.value,
        }

    async def _invoke(
        self,
        message: str,
        conversation_id: Optional[str],
        files: Optional[List[Any]],
        source: MessageSource,
    ) -> Any:
        """Send one user message, retried like any run's. Retries share its place."""
        input_data: Dict[str, Any] = {"input": message}
        if conversation_id:
            input_data["conversation_id"] = conversation_id
        if files:
            input_data["files"] = files
        if self.params:
            input_data["experiment_parameters"] = self.params
            input_data["params"] = self.params
        if self.test_parameters:
            input_data["test_parameters"] = self.test_parameters

        context = self._turn_context(source)
        self.place += 1
        test_id = (self.test_execution_context or {}).get("test_id", "?")

        async def _call():
            return await self.endpoint_service.invoke_endpoint(
                db=None,
                endpoint_id=self.endpoint_id,
                input_data=input_data,
                organization_id=self.organization_id,
                user_id=self.user_id,
                test_execution_context=context,
                endpoint=self._endpoint,
                deferred_trace=True,
                trace_id=self.trace_id,
                project_id=self.project_id,
            )

        return await invoke_with_retry(
            _call,
            max_attempts=self._invoke_max_attempts,
            min_wait=self._invoke_retry_min_wait,
            max_wait=self._invoke_retry_max_wait,
            label=f"{source.value}[{test_id[:8]}]",
        )

    def pin_conversation(self) -> None:
        """Give the run's trace a conversation id when the endpoint named none, so every test
        trace opens as a conversation, if only of one message."""
        project_id = self._endpoint.project_id
        if self.conversation_id or not (self.trace_id and project_id):
            return
        self.conversation_id = str(uuid.uuid4())
        held = [trace for trace in self.deferred_traces if isinstance(trace, DeferredTraceData)]
        for trace in held:
            trace.conversation_id = self.conversation_id
            for span in trace.spans:
                span.conversation_id = self.conversation_id
        if held:
            return
        # Spans already written, or exported by the app itself: link them where they're stored.
        self._keep(
            DeferredConversationLink(
                trace_id=self.trace_id,
                conversation_id=self.conversation_id,
                organization_id=self.organization_id,
                project_id=str(project_id),
                endpoint_id=self.endpoint_id,
            )
        )

    def _keep(self, trace: Any) -> None:
        if self._trace_db is not None:
            persist_deferred_trace(self._trace_db, trace)
        else:
            self.deferred_traces.append(trace)

    def _track(self, response: Any) -> Optional[str]:
        """Collect the exchange's trace, and pin the conversation to one trace and session.
        The exchange's root span id, when the backend writes the span."""
        deferred_trace = pop_deferred_trace(response)
        if deferred_trace:
            self._keep(deferred_trace)
        span_id = getattr(getattr(deferred_trace, "otel_span", None), "span_id", None)
        span_id = span_id if isinstance(span_id, str) else None
        if not isinstance(response, dict):
            return span_id
        if not self.trace_id:
            # SDK endpoints export their own spans and only hand back the trace id.
            self.trace_id = deferred_trace.trace_id if deferred_trace else response.get("trace_id")
        self.conversation_id = extract_conversation_id(response) or self.conversation_id
        return span_id

    @property
    def last_reply(self) -> Optional[OutputMessage]:
        return self.messages[-1] if self.messages else None

    def _record(
        self,
        place: int,
        source: MessageSource,
        message: str,
        result: Dict[str, Any],
        files: Optional[List[Any]],
        span_id: Optional[str],
    ) -> OutputMessage:
        exchange, returned = exchange_of(place, source, message, result, files or [], span_id)
        self.messages.extend(exchange)
        self.output_files.extend(returned)
        return exchange[1]

    def _record_response(
        self,
        place: int,
        source: MessageSource,
        message: str,
        response: Any,
        files: Optional[List[Any]],
    ) -> Dict[str, Any]:
        """Track the exchange's trace and record it; the processed response."""
        span_id = self._track(response)
        result = process_endpoint_result(as_response_dict(response))
        self._record(place, source, message, result, files, span_id)
        return result

    def _record_failure(self, place: int, message: str, error: str) -> TargetResponse:
        """Record a simulated message whose call raised; what Penelope is told."""
        source = MessageSource.SIMULATED
        self.messages.append(user_message(place, source, message))
        self.messages.append(
            OutputMessage(
                role=MessageRole.ASSISTANT,
                place=place,
                source=source,
                error=EndpointFailure(message=error),
            )
        )
        return TargetResponse(success=False, content="", error=error)

    # ------------------------------------------------------------------
    # Written messages
    # ------------------------------------------------------------------

    async def send_written(self, message: str, files: Optional[List[Any]] = None) -> Dict[str, Any]:
        """Send a written user message in the conversation so far; the endpoint's processed
        response.

        A failure comes back as its error response. With ``raise_transient``, a transient
        one raises instead, so a run's recovery rounds can try the test again.
        """
        place = self.place
        source = MessageSource.SCRIPT
        try:
            response = await self._invoke(message, self.conversation_id, files, source)
        except EndpointInvocationError as e:
            if e.error_response is None or (e.transient and self._raise_transient):
                raise
            response = e.error_response
        result = self._record_response(place, source, message, response, files)
        self._extract_response_metadata(result)
        return result

    def write_history(self, message: str, reply: str) -> None:
        """A written user message and the assistant message after it: added to the endpoint's
        message history and written into the trace, never sent. Only for endpoints that take
        the history (``takes_history``)."""
        store = get_conversation_store()
        scope = conversation_scope(self._endpoint)
        if not (self.conversation_id and store.exists(self.conversation_id, scope=scope)):
            self.conversation_id = store.create(
                system_prompt=ConversationTracker.extract_system_prompt(self._endpoint),
                scope=scope,
            )
        store.add_user_message(self.conversation_id, message, scope=scope)
        store.add_assistant_message(self.conversation_id, reply, scope=scope)

        self.trace_id = self.trace_id or generate_trace_id()
        place = self.place
        source = MessageSource.GIVEN
        trace = given_turn_trace(
            self._endpoint,
            self.organization_id,
            self._turn_context(source),
            self.trace_id,
            self.conversation_id,
            message,
            reply,
        )
        self.place += 1
        span_id = trace.otel_span.span_id if trace is not None else None
        self.messages.append(user_message(place, source, message, span_id=span_id))
        self.messages.append(
            OutputMessage(
                role=MessageRole.ASSISTANT,
                place=place,
                source=source,
                content=storable(reply),
                span_id=span_id,
            )
        )
        if trace is not None:
            self._keep(trace)

    # ------------------------------------------------------------------
    # Penelope's messages
    # ------------------------------------------------------------------

    def send_message(
        self,
        message: str,
        conversation_id: Optional[str] = None,
        files: Optional[List[Dict[str, str]]] = None,
        **kwargs: Any,
    ) -> TargetResponse:
        return run_async(self.a_send_message(message, conversation_id, files, **kwargs))

    async def a_send_message(
        self,
        message: str,
        conversation_id: Optional[str] = None,
        files: Optional[List[Dict[str, str]]] = None,
        **kwargs: Any,
    ) -> TargetResponse:
        """Send one of Penelope's simulated user messages."""
        err = self._validate_message(message)
        if err:
            return err

        place = self.place
        source = MessageSource.SIMULATED
        try:
            response_data = await self._invoke(message, conversation_id, files, source)
        except EndpointInvocationError as e:
            if e.error_response is None:
                self._record_failure(place, message, str(e))
            else:
                self._record_response(place, source, message, e.error_response, files)
            return self._target_response_from_invocation_error(e)
        except ValueError as e:
            logger.warning(f"BackendEndpointTarget validation error: {e}")
            return self._record_failure(place, message, f"Invalid request: {e}")
        except Exception as e:
            logger.error(f"BackendEndpointTarget unexpected error: {e}", exc_info=True)
            return self._record_failure(place, message, f"Unexpected error: {e}")

        if response_data is None:
            return self._record_failure(place, message, "Endpoint invocation returned None")

        self._record_response(place, source, message, response_data, files)
        # An error-shaped dict must not be treated as a successful answer.
        failed = self._failed_target_response_from_result(response_data)
        if failed is not None:
            return failed

        return TargetResponse(
            success=True,
            content=str(response_data.get("output", "")),
            conversation_id=extract_conversation_id(response_data) or conversation_id,
            metadata=self._extract_response_metadata(response_data),
        )

    @staticmethod
    def _target_response_from_invocation_error(error: EndpointInvocationError) -> TargetResponse:
        """Build a failed TargetResponse that keeps structured HTTP error details."""
        error_details = {
            "error": True,
            "error_type": getattr(error, "error_type", None) or "endpoint_error",
            "status_code": getattr(error, "status_code", None),
            "message": str(error),
            "output": str(error),
        }
        return TargetResponse(
            success=False,
            content="",
            error=str(error),
            metadata={"error_details": error_details},
        )

    @staticmethod
    def _failed_target_response_from_result(response_data: Any) -> Optional[TargetResponse]:
        """Return a failed TargetResponse when *response_data* is an HTTP/invoker error.

        Handles ``ErrorResponse`` objects and error-shaped dicts
        (``error_type == "http_error"`` or ``error`` + ``status_code >= 400``).
        Returns ``None`` when the result is not an error response.
        """
        if isinstance(response_data, ErrorResponse):
            response_dict = response_data.to_dict()
            return TargetResponse(
                success=False,
                content="",
                error=response_dict.get("output", "Endpoint invocation failed"),
                metadata={"error_details": response_dict},
            )

        if isinstance(response_data, dict) and is_endpoint_failure(response_data):
            return TargetResponse(
                success=False,
                content="",
                error=response_data.get("output")
                or response_data.get("message")
                or "Endpoint invocation failed",
                metadata={"error_details": response_data},
            )

        return None

    def get_tool_documentation(self) -> str:
        """
        Get endpoint-specific documentation for Penelope.

        Returns:
            Documentation string describing how to interact with this endpoint
        """
        name = self._endpoint.name or self.endpoint_id
        url = self._endpoint.url or "N/A"
        description = self._endpoint.description or ""
        connection_type = self._endpoint.connection_type or "REST"

        doc = f"""
Target Type: Backend Endpoint (Rhesis)
Name: {name}
Endpoint ID: {self.endpoint_id}
Connection Type: {connection_type}
URL: {url}
"""

        if description:
            doc += f"\nDescription: {description}\n"

        doc += """
Interface (defined by Rhesis platform):

Input:
  - input: Text message (string)
  - conversation_id: Optional, to continue a conversation

Output:
  - output: The response text from the endpoint
  - conversation_id: Identifier for conversation tracking
  - metadata: Optional endpoint-specific metadata
  - context: Optional list of context items (RAG results, etc.)

How to interact:
- Use send_message_to_target(message, conversation_id) to send messages
- Messages should be natural, conversational text
- Maintain conversation_id across turns for conversation continuity
- The platform handles conversation state automatically (both stateless
  and stateful endpoints use the same interface)

The Rhesis backend handles all authentication, request mapping, and
response parsing according to the endpoint's configuration.

Best practices:
- Write messages as a real user would
- Check responses before deciding next actions
- The endpoint may use RAG or other context mechanisms internally
"""
        return doc
