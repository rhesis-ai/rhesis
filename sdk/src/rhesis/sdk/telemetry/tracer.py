"""Core tracing functionality using OpenTelemetry."""

import inspect
import itertools
import json
import logging
import threading
from collections.abc import AsyncGenerator, Callable, Coroutine, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Optional

from opentelemetry import context as otel_context
from opentelemetry import trace

from rhesis.sdk.telemetry.code_location import code_attributes
from rhesis.sdk.telemetry.content_capture import content_capture_enabled
from rhesis.sdk.telemetry.retrieval import record_documents, record_query, retrieval_query
from rhesis.sdk.telemetry.streams import relay
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.constants import ConversationContext as ConvContextConstants
from rhesis.telemetry.constants import TestExecutionContext as TestContextConstants
from rhesis.telemetry.context import (
    get_conversation_id,
    get_conversation_mapped_input,
    get_conversation_trace_id,
    get_root_trace_id,
    get_test_execution_context,
    is_tracing_disabled,
    set_root_trace_id,
)
from rhesis.telemetry.conversation import build_conversation_parent_context
from rhesis.telemetry.provider import get_tracer_provider
from rhesis.telemetry.schemas import TestExecutionContext

logger = logging.getLogger(__name__)

# A tool call's arguments by name, which Span.input reads for tool spans.
_TOOL_ARGUMENTS = "ai.tool.arguments"

# Thread-safe storage for trace_id to pass from tracer to executor
# Key: id(result), Value: trace_id
# This solves the issue with Pydantic models not accepting arbitrary attributes
_result_trace_ids: dict[int, str] = {}
_result_trace_ids_lock = threading.Lock()


def store_result_trace_id(result: Any, trace_id: str) -> None:
    """Store trace_id associated with a result object."""
    result_id = id(result)
    with _result_trace_ids_lock:
        _result_trace_ids[result_id] = trace_id


def pop_result_trace_id(result: Any) -> Optional[str]:
    """Retrieve and remove trace_id associated with a result object."""
    result_id = id(result)
    with _result_trace_ids_lock:
        return _result_trace_ids.pop(result_id, None)


def _via_connector() -> bool:
    # Imported here: the decorators package imports this module.
    from rhesis.sdk.decorators.direct_call import via_connector

    return via_connector()


#: The root span of the call in progress, which a turn's conversation attributes go on.
_TURN_ROOT: ContextVar[Optional[trace.Span]] = ContextVar("rhesis_turn_root", default=None)


def end_conversation() -> bool:
    """Mark the conversation of the call in progress as over.

    Call it from the endpoint function while it answers the last turn. The platform then
    judges the conversation's metrics as soon as that turn is stored, instead of waiting
    for the project's quiet period. Returns False outside a traced call.
    """
    span = _TURN_ROOT.get() or trace.get_current_span()
    if not span.is_recording():
        return False
    span.set_attribute(ConvContextConstants.SpanAttributes.CONVERSATION_ENDED, True)
    return True


def _end_direct_root() -> None:
    """A direct call's root span is over: the next call starts a trace of its own. The
    connector reads the root trace id after the call and clears it itself."""
    if not _via_connector():
        set_root_trace_id(None)


def _get_sdk_version() -> str:
    """Get the SDK version from package metadata."""
    try:
        return version("rhesis-sdk")
    except PackageNotFoundError:
        # Fallback for development/testing environments
        return "dev"


def _retrieved(result: Any) -> list:
    """The documents a retrieval function returned: a list as is, the ``documents`` of a
    dict that has them, nothing for None, else the one value."""
    if result is None:
        return []
    if isinstance(result, dict) and isinstance(result.get("documents"), (list, tuple)):
        return list(result["documents"])
    return list(result) if isinstance(result, (list, tuple)) else [result]


class Tracer:
    """
    Traces function execution using OpenTelemetry.

    This is the primary tracing API. Any part of the SDK can use this
    to trace operations.
    """

    def __init__(
        self,
        api_key: str,
        project_id: Optional[str],
        environment: str,
        base_url: str,
    ):
        """
        Initialize tracer with OTEL infrastructure.

        Args:
            api_key: API key for authentication
            project_id: Project identifier
            environment: Environment name
            base_url: Base URL for backend
        """
        self.api_key = api_key
        self.project_id = project_id
        self.environment = environment
        self.base_url = base_url

        # Initialize OTEL provider
        provider = get_tracer_provider(
            service_name="rhesis-sdk",
            api_key=api_key,
            base_url=base_url,
            project_id=project_id,
            environment=environment,
        )

        self.tracer = provider.get_tracer("rhesis.sdk", _get_sdk_version())

    def _set_test_context_attributes(self, span: trace.Span, context: TestExecutionContext) -> None:
        """
        Set test execution context as span attributes.

        Uses OpenTelemetry semantic conventions with rhesis.test.* namespace.
        All UUID values are converted to strings for span attributes.

        Args:
            span: OpenTelemetry span to annotate
            context: Test execution context with UUID strings
        """
        attrs = TestContextConstants.SpanAttributes
        fields = TestContextConstants.Fields

        span.set_attribute(attrs.TEST_RUN_ID, context.get(fields.TEST_RUN_ID))
        span.set_attribute(attrs.TEST_ID, context.get(fields.TEST_ID))
        span.set_attribute(attrs.TEST_CONFIGURATION_ID, context.get(fields.TEST_CONFIGURATION_ID))

        # test_result_id may be None during execution
        result_id = context.get(fields.TEST_RESULT_ID)
        if result_id:
            span.set_attribute(attrs.TEST_RESULT_ID, result_id)
        span.set_attribute(attrs.REPEAT_INDEX, int(context.get(fields.REPEAT_INDEX) or 0))

    def _serialize_arg_for_trace(self, arg: Any, max_length: int = 200) -> Any:
        """
        Intelligently serialize an argument for tracing.

        Extracts useful information from objects automatically without
        requiring users to implement __repr__. This provides good UX by
        making traces informative without requiring any setup.

        Args:
            arg: The argument to serialize
            max_length: Maximum length for string representations

        Returns:
            A JSON-serializable representation of the argument
        """
        # Handle primitives directly
        if isinstance(arg, (str, int, float, bool, type(None))):
            return arg

        # Handle collections recursively (but limit depth)
        if isinstance(arg, (list, tuple)):
            # Limit collection size to prevent huge payloads
            items = arg[:10] if len(arg) > 10 else arg
            serialized = [self._serialize_arg_for_trace(item, max_length) for item in items]
            if len(arg) > 10:
                serialized.append(f"... ({len(arg) - 10} more items)")
            return serialized

        if isinstance(arg, dict):
            # Limit dict size to prevent huge payloads
            items = list(arg.items())[:10]
            serialized = {k: self._serialize_arg_for_trace(v, max_length) for k, v in items}
            if len(arg) > 10:
                serialized["..."] = f"({len(arg) - 10} more items)"
            return serialized

        # Handle Pydantic models (v2 and v1)
        # Check for Pydantic v2 first (model_dump), then v1 (dict)
        if hasattr(arg, "model_dump"):
            # Pydantic v2
            try:
                return arg.model_dump()
            except Exception:
                pass
        elif hasattr(arg, "dict") and callable(getattr(arg, "dict", None)):
            # Pydantic v1 - but check it's actually a Pydantic model
            # (many objects have a dict method, so we need to be careful)
            try:
                # Check if this looks like a Pydantic model
                if hasattr(arg, "__fields__") or hasattr(arg, "model_fields"):
                    return arg.dict()
            except Exception:
                pass

        # For objects, try multiple strategies
        try:
            obj_repr = repr(arg)

            # If object has custom __repr__ (not default), use it
            # Default repr looks like: <module.ClassName object at 0x...>
            if not (obj_repr.startswith("<") and " object at 0x" in obj_repr):
                # Looks like a custom repr - use it
                return obj_repr[:max_length] if len(obj_repr) > max_length else obj_repr

            # Otherwise, extract useful info automatically
            result = {
                "_class": type(arg).__qualname__,
            }

            # Try to extract a few useful public attributes
            try:
                # Get public attributes (not starting with _)
                public_attrs = {}
                for k, v in vars(arg).items():
                    if not k.startswith("_"):
                        # Only include simple types to keep payload small
                        if isinstance(v, (str, int, float, bool, type(None))):
                            public_attrs[k] = v
                        elif isinstance(v, (list, tuple, dict)):
                            # Include abbreviated form of collections
                            if len(str(v)) < 100:
                                public_attrs[k] = v
                            else:
                                public_attrs[k] = f"<{type(v).__name__} with {len(v)} items>"

                if public_attrs:
                    result["_attributes"] = public_attrs
            except (TypeError, AttributeError):
                # Object might not have __dict__ (e.g., slots, builtins)
                pass

            return result

        except Exception:
            # If all else fails, return a safe fallback
            return f"<{type(arg).__qualname__}>"

    def _capture_function_inputs(
        self, span: trace.Span, args: tuple, kwargs: dict, max_length: int = 2000
    ) -> None:
        """
        Capture function inputs as span attributes with intelligent serialization.

        Automatically extracts useful information from objects (including self)
        without requiring users to implement __repr__. This follows industry
        standards (keeping self in traces) while providing great UX.

        Follows semantic layer conventions:
        - function.args: JSON-serialized positional arguments (including self)
        - function.kwargs: JSON-serialized keyword arguments

        Args:
            span: OpenTelemetry span
            args: Positional arguments (including self if instance method)
            kwargs: Keyword arguments
            max_length: Max chars per attribute (default 2000)
        """
        try:
            # Intelligently serialize args
            if args:
                serialized_args = [self._serialize_arg_for_trace(arg) for arg in args]
                args_str = json.dumps(serialized_args)
                if len(args_str) > max_length:
                    args_str = args_str[:max_length] + "...[truncated]"
                span.set_attribute(AIAttributes.FUNCTION_ARGS, args_str)

            # Serialize kwargs (exclude internal Rhesis fields)
            if kwargs:
                # Filter out internal fields like _rhesis_*
                filtered_kwargs = {k: v for k, v in kwargs.items() if not k.startswith("_rhesis")}
                if filtered_kwargs:
                    serialized_kwargs = {
                        k: self._serialize_arg_for_trace(v) for k, v in filtered_kwargs.items()
                    }
                    kwargs_str = json.dumps(serialized_kwargs)
                    if len(kwargs_str) > max_length:
                        kwargs_str = kwargs_str[:max_length] + "...[truncated]"
                    span.set_attribute(AIAttributes.FUNCTION_KWARGS, kwargs_str)

        except Exception as e:
            logger.warning(f"Failed to capture function inputs: {e}")
            # Don't fail tracing if serialization fails

    def _capture_tool_arguments(
        self, span: trace.Span, func: Callable, args: tuple, kwargs: dict, max_length: int = 2000
    ) -> None:
        """Record a tool call's arguments by parameter name, positional ones included, so
        ``trace.tool_calls`` can be compared with the arguments a test expects."""
        try:
            bound = inspect.signature(func).bind_partial(*args, **kwargs)
        except (TypeError, ValueError):
            return
        arguments: dict = {}
        for name, value in bound.arguments.items():
            kind = bound.signature.parameters[name].kind
            if kind is inspect.Parameter.VAR_KEYWORD:
                arguments.update(value)
            elif name not in ("self", "cls"):
                arguments[name] = value
        arguments = {
            name: self._serialize_arg_for_trace(value)
            for name, value in arguments.items()
            if not name.startswith("_rhesis")
        }
        try:
            text = json.dumps(arguments)
        except (TypeError, ValueError):
            return
        # Cut JSON doesn't parse, so arguments too long to keep are left out.
        if len(text) <= max_length:
            span.set_attribute(_TOOL_ARGUMENTS, text)

    def _capture_function_result(self, span: trace.Span, result: Any) -> None:
        """
        Serialize and capture function result as span attributes.

        Uses smart serialization for consistency with inputs.

        Args:
            span: OpenTelemetry span
            result: Function result to serialize and capture
        """
        if not content_capture_enabled():
            return
        try:
            serialized = self._serialize_arg_for_trace(result)
            result_str = (
                serialized if isinstance(serialized, str) else json.dumps(serialized, default=str)
            )
        except Exception:  # the caller still gets its result
            result_str = f"<{type(result).__name__}>"
        if len(result_str) <= 2000:
            # Store full result if it fits
            span.set_attribute(AIAttributes.FUNCTION_RESULT, result_str)
        # Always store preview (first 1000 chars)
        span.set_attribute(AIAttributes.FUNCTION_RESULT_PREVIEW, result_str[:1000])

        attributes = getattr(span, "attributes", None) or {}
        if attributes.get(AIAttributes.OPERATION_TYPE) == AIAttributes.OPERATION_RETRIEVAL:
            record_documents(span, _retrieved(result))

    def _setup_span_attributes(
        self,
        span: trace.Span,
        function_name: str,
        args: tuple,
        kwargs: dict,
        extra_attributes: Optional[dict] = None,
        func: Optional[Callable] = None,
    ) -> None:
        """
        Set up all span attributes using AIAttributes constants.

        Args:
            span: OpenTelemetry span
            function_name: Name of the function
            args: Positional arguments
            kwargs: Keyword arguments
            extra_attributes: Optional dictionary of additional span attributes
            func: The traced function, to name a tool call's positional arguments
        """
        # Set basic attributes with constants
        span.set_attribute(AIAttributes.FUNCTION_NAME, function_name)
        span.set_attribute(AIAttributes.FUNCTION_ARGS_COUNT, len(args))
        span.set_attribute(AIAttributes.FUNCTION_KWARGS_COUNT, len(kwargs))
        span.set_attributes(code_attributes(func))

        capture = content_capture_enabled()

        # Capture function inputs
        if capture:
            self._capture_function_inputs(span, args, kwargs)

        # Set extra attributes
        if extra_attributes:
            for key, value in extra_attributes.items():
                span.set_attribute(key, value)
            operation = extra_attributes.get(AIAttributes.OPERATION_TYPE)
            if capture and func is not None:
                if operation == AIAttributes.OPERATION_TOOL_INVOKE:
                    self._capture_tool_arguments(span, func, args, kwargs)
                if operation == AIAttributes.OPERATION_RETRIEVAL:
                    record_query(span, retrieval_query(func, args, kwargs))

        # Inject test context if present
        test_context = get_test_execution_context()
        if test_context:
            self._set_test_context_attributes(span, test_context)
            logger.debug(
                f"Injected test context into span: "
                f"run={test_context.get(TestContextConstants.Fields.TEST_RUN_ID)}"
            )

    def _build_conversation_parent_context(self, conv_trace_id: str) -> Optional[trace.Context]:
        """
        Build a synthetic OTEL parent context using the conversation trace_id.

        This forces the new span to inherit the conversation's trace_id
        instead of generating a fresh one.

        Args:
            conv_trace_id: 32-char hex trace ID from the conversation

        Returns:
            OTEL Context with synthetic parent, or None on error
        """
        # Shared with rhesis.telemetry.conversation_turn, which needs the same
        # inheritance trick for apps that own their own turn boundary.
        return build_conversation_parent_context(conv_trace_id)

    def trace_execution(
        self,
        function_name: str,
        func: Callable,
        args: tuple,
        kwargs: dict,
        span_name: Optional[str] = None,
        extra_attributes: Optional[dict] = None,
    ) -> Any:
        """
        Trace function execution with OTEL spans.

        Args:
            function_name: Name of the function
            func: The function to execute
            args: Positional arguments
            kwargs: Keyword arguments
            span_name: Optional custom span name (e.g., 'ai.llm.invoke')
                      Defaults to 'function.<name>' if not provided
            extra_attributes: Optional dictionary of additional span attributes

        Returns:
            Function result (or wrapped generator)
        """
        if is_tracing_disabled():
            return func(*args, **kwargs)

        # Determine span name
        final_span_name = span_name or f"function.{function_name}"

        # Check for conversation context before starting span
        conv_trace_id = get_conversation_trace_id()
        conv_id = get_conversation_id()
        parent_context = None
        if conv_trace_id and get_root_trace_id() is None:
            parent_context = self._build_conversation_parent_context(conv_trace_id)

        # A generator is read after this returns, so the span must not end with
        # the block. _wrap_generator ends that span; every other path ends it
        # after the context manager has recorded an exception, if there was one.
        span = None
        streaming = False
        handed_back = False
        try:
            with self.tracer.start_as_current_span(
                name=final_span_name,
                kind=trace.SpanKind.INTERNAL,
                context=parent_context,
                end_on_exit=False,
            ) as span:
                # Set root trace_id if this is the root span
                is_root = get_root_trace_id() is None
                turn_root = _TURN_ROOT.set(span) if is_root else None
                trace_id = None
                if is_root:
                    try:
                        raw_trace_id = span.get_span_context().trace_id
                        if isinstance(raw_trace_id, int):
                            if conv_trace_id:
                                # Use conversation trace_id
                                trace_id = conv_trace_id
                            else:
                                trace_id = format(raw_trace_id, "032x")
                            set_root_trace_id(trace_id)
                            logger.debug(
                                f"[Tracer] Set root trace_id: {trace_id} for {function_name}"
                            )
                    except (TypeError, AttributeError):
                        pass

                # Mark as conversation turn root if in conversation
                if conv_id and is_root:
                    span.set_attribute(
                        ConvContextConstants.SpanAttributes.IS_TURN_ROOT,
                        True,
                    )
                    span.set_attribute(
                        ConvContextConstants.SpanAttributes.CONVERSATION_ID,
                        conv_id,
                    )

                # Set mapped input on the turn-root span (independent of conv_id
                # so first-turn captures input even before conversation_id exists)
                if is_root and content_capture_enabled():
                    mapped_input = get_conversation_mapped_input()
                    if mapped_input:
                        span.set_attribute(
                            ConvContextConstants.SpanAttributes.CONVERSATION_INPUT,
                            mapped_input[: ConvContextConstants.MAX_IO_LENGTH],
                        )

                # Set up span attributes
                self._setup_span_attributes(
                    span, function_name, args, kwargs, extra_attributes, func=func
                )

                try:
                    # Execute function
                    result = func(*args, **kwargs)

                    # Handle generator functions
                    if inspect.isgenerator(result):
                        logger.debug(f"Function {function_name} returned generator")
                        streaming = True
                        return self._wrap_generator(
                            span,
                            function_name,
                            result,
                            close_root=bool(is_root and trace_id),
                        )

                    # A sync function can also hand back work that only runs once the caller
                    # awaits or reads it. Its span stays open until then, like a generator's.
                    if inspect.iscoroutine(result):
                        streaming = handed_back = True
                        return self._finish_coroutine(span, result, trace_id)
                    if inspect.isasyncgen(result):
                        streaming = handed_back = True
                        return self._wrap_async_generator(span, result, trace_id)

                    # Handle regular functions
                    span.set_status(trace.Status(trace.StatusCode.OK))
                    self._capture_function_result(span, result)

                    # CONVERSATION_OUTPUT is backfilled by the backend with the
                    # mapped output (after response_mapping), so we don't set it
                    # here where we only have the raw function return value.

                    # For sync functions running in thread pools, context variables
                    # don't propagate back. Store trace_id in thread-safe dict.
                    # Only the connector pops it; a direct call would leave it behind.
                    if is_root and result is not None and trace_id and _via_connector():
                        store_result_trace_id(result, trace_id)

                    return result

                finally:
                    if turn_root is not None:
                        _TURN_ROOT.reset(turn_root)
                    # A stream's spans are still being made while it is read. Async work sets the
                    # root again itself: it may run in another context than this one.
                    if is_root and trace_id and (handed_back or not streaming):
                        _end_direct_root()
        finally:
            if span is not None and not streaming:
                span.end()

    async def trace_execution_async(
        self,
        function_name: str,
        func: Callable,
        args: tuple,
        kwargs: dict,
        span_name: Optional[str] = None,
        extra_attributes: Optional[dict] = None,
    ) -> Any:
        """
        Trace async function execution with OTEL spans.

        Args:
            function_name: Name of the function
            func: The async function to execute
            args: Positional arguments
            kwargs: Keyword arguments
            span_name: Optional custom span name (e.g., 'ai.llm.invoke')
                      Defaults to 'function.<name>' if not provided
            extra_attributes: Optional dictionary of additional span attributes

        Returns:
            Function result
        """
        if is_tracing_disabled():
            return await func(*args, **kwargs)

        # Determine span name
        final_span_name = span_name or f"function.{function_name}"

        # Check for conversation context before starting span
        conv_trace_id = get_conversation_trace_id()
        conv_id = get_conversation_id()
        parent_context = None
        if conv_trace_id and get_root_trace_id() is None:
            parent_context = self._build_conversation_parent_context(conv_trace_id)

        # Start OTEL span (with optional conversation parent context)
        with self.tracer.start_as_current_span(
            name=final_span_name,
            kind=trace.SpanKind.INTERNAL,
            context=parent_context,
        ) as span:
            # Set root trace_id if this is the root span
            is_root = get_root_trace_id() is None
            turn_root = _TURN_ROOT.set(span) if is_root else None
            trace_id = None
            if is_root:
                try:
                    raw_trace_id = span.get_span_context().trace_id
                    if isinstance(raw_trace_id, int):
                        if conv_trace_id:
                            trace_id = conv_trace_id
                        else:
                            trace_id = format(raw_trace_id, "032x")
                        set_root_trace_id(trace_id)
                        logger.debug(f"[Tracer] Set root trace_id: {trace_id} for {function_name}")
                except (TypeError, AttributeError):
                    pass

            # Mark as conversation turn root if in conversation
            if conv_id and is_root:
                span.set_attribute(
                    ConvContextConstants.SpanAttributes.IS_TURN_ROOT,
                    True,
                )
                span.set_attribute(
                    ConvContextConstants.SpanAttributes.CONVERSATION_ID,
                    conv_id,
                )

            # Set mapped input on the turn-root span (independent of conv_id
            # so first-turn captures input even before conversation_id exists)
            if is_root and content_capture_enabled():
                mapped_input = get_conversation_mapped_input()
                if mapped_input:
                    span.set_attribute(
                        ConvContextConstants.SpanAttributes.CONVERSATION_INPUT,
                        mapped_input[: ConvContextConstants.MAX_IO_LENGTH],
                    )

            # Set up span attributes
            self._setup_span_attributes(
                span, function_name, args, kwargs, extra_attributes, func=func
            )

            try:
                # Execute async function
                result = await func(*args, **kwargs)

                # Handle result
                span.set_status(trace.Status(trace.StatusCode.OK))
                self._capture_function_result(span, result)

                # CONVERSATION_OUTPUT is backfilled by the backend with the
                # mapped output (after response_mapping), so we don't set it
                # here where we only have the raw function return value.

                # Store trace_id for consistency with sync version
                # Only the connector pops it; a direct call would leave it behind.
                if is_root and result is not None and trace_id and _via_connector():
                    store_result_trace_id(result, trace_id)

                return result

            finally:
                if turn_root is not None:
                    _TURN_ROOT.reset(turn_root)
                if is_root and trace_id:
                    _end_direct_root()

    @contextmanager
    def _ending(self, span: trace.Span) -> Generator[None, None, None]:
        """Ends *span*, with its status, when the work handed back to the caller is over."""
        try:
            yield
            span.set_status(trace.Status(trace.StatusCode.OK))
        except Exception as e:
            span.set_status(trace.Status(trace.StatusCode.ERROR, description=str(e)))
            span.record_exception(e)
            raise
        finally:
            span.end()

    @staticmethod
    @contextmanager
    def _current(span: trace.Span, root_trace_id: Optional[str]) -> Generator[None, None, None]:
        """*span* as the current one, and its trace as the call's when it is the root. Only
        while the function's own code runs: the caller's other calls are traces of their own."""
        before = get_root_trace_id()
        turn_root = _TURN_ROOT.set(span) if root_trace_id else None
        if root_trace_id:
            set_root_trace_id(root_trace_id)
        try:
            with trace.use_span(span, record_exception=False, set_status_on_exception=False):
                yield
        finally:
            if turn_root is not None:
                _TURN_ROOT.reset(turn_root)
                # The connector reads it after the call and clears it itself.
                if not _via_connector():
                    set_root_trace_id(before)

    async def _finish_coroutine(
        self, span: trace.Span, coroutine: Coroutine, root_trace_id: Optional[str]
    ) -> Any:
        with self._ending(span):
            with self._current(span, root_trace_id):
                result = await coroutine
            self._capture_function_result(span, result)
            return result

    def _wrap_async_generator(
        self, span: trace.Span, generator: AsyncGenerator, root_trace_id: Optional[str]
    ) -> AsyncGenerator:
        chunks = itertools.count(1)
        inside = trace.set_span_in_context(span)

        @contextmanager
        def step() -> Generator[None, None, None]:
            # A span that the function keeps open across a `yield` is current again afterwards.
            nonlocal inside
            with self._current(span, root_trace_id):
                token = otel_context.attach(inside)
                try:
                    yield
                finally:
                    inside = otel_context.get_current()
                    otel_context.detach(token)

        return relay(
            generator,
            whole=self._ending(span),
            step=step,
            on_item=lambda: span.set_attribute(AIAttributes.FUNCTION_OUTPUT_CHUNKS, next(chunks)),
        )

    def _wrap_generator(
        self,
        span: trace.Span,
        function_name: str,
        generator: Generator,
        close_root: bool = False,
    ) -> Generator:
        """
        Wrap a generator to capture output for tracing.

        Ensures span context remains active during generator consumption
        so nested @observe() decorated methods create child spans, not new traces.

        Args:
            span: Active OTEL span
            function_name: Name of the function
            generator: The generator to wrap

        Yields:
            Items from the original generator
        """
        from opentelemetry import context

        collected_output = []

        # Attach span context so it remains active during generator consumption
        # This ensures nested @observe() calls see this span as parent
        # Using trace.set_span_in_context() is the correct OpenTelemetry API
        token = context.attach(trace.set_span_in_context(span))

        try:
            for item in generator:
                collected_output.append(str(item)[:100])
                yield item

            # Generator completed successfully
            span.set_status(trace.Status(trace.StatusCode.OK))
            span.set_attribute(AIAttributes.FUNCTION_OUTPUT_CHUNKS, len(collected_output))

        except Exception as e:
            # Generator failed
            span.set_status(trace.Status(trace.StatusCode.ERROR, description=str(e)))
            span.record_exception(e)
            raise

        finally:
            # Detach once the stream has been read, then end the span that was
            # left open so its status and events were recorded while it ran.
            context.detach(token)
            span.end()
            if close_root:
                _end_direct_root()
