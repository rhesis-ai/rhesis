"""OpenAI SDK integration.

Wraps ``create`` and ``parse`` of ``chat.completions`` and ``responses`` on the sync and
async clients so a direct call to the OpenAI API (or any OpenAI-compatible endpoint) is
recorded as an ``ai.llm.invoke`` span, streamed or not, with no change to the calling code.
"""

import functools
import logging
import sys
from typing import Any, Callable, Iterator, List, Optional, Tuple, Type

from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode

from rhesis.sdk.telemetry.integrations.base import BaseIntegration
from rhesis.sdk.telemetry.integrations.genai import content_capture_enabled
from rhesis.sdk.telemetry.utils import identify_provider_from_model_name
from rhesis.sdk.telemetry.utils.provider_detection import PROVIDER_AZURE, PROVIDER_OPENAI
from rhesis.telemetry.attributes import MAX_CONTENT_LENGTH, AIAttributes, AIEvents
from rhesis.telemetry.context import is_llm_observation_active, is_tracing_disabled
from rhesis.telemetry.genai import GEN_AI_OPERATION_NAME, OP_CHAT
from rhesis.telemetry.schemas import AIOperationType
from rhesis.telemetry.token_extraction import extract_cache_tokens, extract_token_usage

logger = logging.getLogger(__name__)

UNKNOWN_MODEL = "unknown"

# Set by ``with_raw_response`` / ``with_streaming_response``.
_RAW_RESPONSE_HEADER = "X-Stainless-Raw-Response"


def _get(obj: Any, name: str) -> Any:
    """Read a field from a dict or an object: request messages come as either."""
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _text(content: Any) -> str:
    """Flatten message content; a multimodal list keeps its text and names the rest."""
    if isinstance(content, (list, tuple)):
        return " ".join(str(_get(part, "text") or f"[{_get(part, 'type')}]") for part in content)
    return str(content or "")


def _message_tools(message: Any) -> List[str]:
    """Name the tools a chat completion message calls."""
    return [str(_get(_get(call, "function"), "name")) for call in _get(message, "tool_calls") or []]


def _tool_called(item: Any) -> Optional[str]:
    """Name the tool a Responses item calls, if it is a tool call.

    Built-in tools, such as web search, are named by the type of the item only.
    """
    kind = str(_get(item, "type"))
    return str(_get(item, "name") or kind) if kind.endswith("_call") else None


def _input_item(item: Any) -> Tuple[Any, str]:
    """Role and text of a Responses ``input`` item, which need not be a message."""
    if role := _get(item, "role"):
        # The Agents SDK reports the messages of a chat completion as input items too.
        tools = ", ".join(_message_tools(item))
        return role, _text(_get(item, "content")) or (f"[Tool calls: {tools}]" if tools else "")
    if tool := _tool_called(item):
        return "assistant", f"[Tool calls: {tool}]"
    # Only a reference to an earlier item may leave its type out.
    kind = str(_get(item, "type") or "item_reference")
    if kind in ("function_call_output", "custom_tool_call_output"):
        return "tool", _text(_get(item, "output"))
    # Reasoning, or what a built-in tool returned, which can be a whole screenshot.
    return "tool" if kind.endswith("_output") else "assistant", f"[{kind}]"


def _completion_text(message: Any) -> Any:
    """Assistant text, or ``refusal`` when content is empty (message and stream delta)."""
    content = _get(message, "content")
    if content:
        return content
    refusal = _get(message, "refusal")
    if isinstance(refusal, str) and refusal:
        return refusal
    return content


def _already_traced(kwargs: dict, caller: str) -> bool:
    """Whether something else records this call, or it cannot be recorded here.

    ``caller`` is the module that made the call, from :func:`_caller_module`.
    """
    if is_tracing_disabled() or is_llm_observation_active():
        return True

    # LangChain has its own integration, and recording its calls here as well would count
    # their tokens twice. It streams by calling ``create`` or the ``stream()`` helper, and
    # otherwise asks for a raw response. A raw response is unparsed, so there would be
    # nothing to read tokens from anyway. The calling module is the only signal for the
    # streamed case:
    # LangChain puts no marker on the request, and its callbacks can run in another
    # context, so a ContextVar set there would not reliably be visible here.
    if caller.startswith("langchain_openai"):
        return True
    if _RAW_RESPONSE_HEADER in (kwargs.get("extra_headers") or {}):
        return True

    # A background response is returned before the model has answered, unless it is streamed.
    if kwargs.get("background") and not kwargs.get("stream"):
        return True

    # Pydantic AI and Microsoft Agent Framework open their own model span and call the
    # client inside it, and the integration for the OpenAI Agents SDK opens one too.
    attributes = getattr(trace.get_current_span(), "attributes", None) or {}
    return (
        attributes.get(GEN_AI_OPERATION_NAME) == OP_CHAT
        or attributes.get(AIAttributes.OPERATION_TYPE) == AIAttributes.OPERATION_LLM_INVOKE
    )


def _caller_module() -> str:
    """Name the module that called the patched method.

    Frames of the ``openai`` package are passed over: its ``stream()`` helper calls
    ``create`` itself, and the caller that matters is whoever called the helper. So are
    those of asyncio and contextlib, which LangChain opens async streams through.
    """
    passed_over = {"openai", "asyncio", "contextlib"}
    frame = sys._getframe(2)
    while frame and frame.f_globals.get("__name__", "").split(".")[0] in passed_over:
        frame = frame.f_back
    return frame.f_globals.get("__name__", "") if frame else ""


def _provider(resource: Any, model: str) -> Optional[str]:
    """Name the provider behind a client, which need not be OpenAI itself."""
    client = getattr(resource, "_client", None)
    if "azure" in type(client).__name__.lower():
        return PROVIDER_AZURE
    if "api.openai.com" in str(getattr(client, "base_url", "")):
        return PROVIDER_OPENAI
    # An OpenAI-compatible endpoint. None lets the backend look the model up itself.
    return identify_provider_from_model_name(model)


def _model_name(span: trace.Span) -> Optional[str]:
    """The model a span says it calls."""
    return (getattr(span, "attributes", None) or {}).get(AIAttributes.MODEL_NAME)


def _set_model(span: trace.Span, resource: Any, model: Any) -> None:
    """Write which model a span calls, and the provider behind the client, unless it says so."""
    if _model_name(span) not in (None, UNKNOWN_MODEL):
        return
    model = str(model or UNKNOWN_MODEL)
    span.set_attribute(AIAttributes.MODEL_NAME, model)
    if provider := _provider(resource, model):
        span.set_attribute(AIAttributes.MODEL_PROVIDER, provider)


class _Call:
    """One traced call: its span, and what the response has said so far.

    Reads chat completions. :class:`_ResponsesCall` reads the Responses API.
    """

    def __init__(self, resource: Any, kwargs: dict, span: Optional[trace.Span] = None) -> None:
        self._model = kwargs.get("model")
        self._capture = content_capture_enabled()
        self._text: List[str] = []
        self._text_length = 0
        self._tools: List[str] = []
        self._usage: Any = None
        self._finish_reason: Optional[str] = None
        self._failure: Optional[str] = None
        self._ended = False

        self.span = span or trace.get_tracer(__name__).start_span(
            AIOperationType.LLM_INVOKE.value, kind=SpanKind.CLIENT
        )
        self.span.set_attribute(AIAttributes.OPERATION_TYPE, AIAttributes.OPERATION_LLM_INVOKE)
        self.span.set_attribute(AIAttributes.LLM_REQUEST_TYPE, "chat")
        _set_model(self.span, resource, self._model)

        if self._capture:
            for role, content in self._prompts(kwargs):
                self.span.add_event(
                    AIEvents.PROMPT,
                    {
                        AIAttributes.PROMPT_ROLE: str(role or "user"),
                        AIAttributes.PROMPT_CONTENT: content[:MAX_CONTENT_LENGTH],
                    },
                )

    def _prompts(self, kwargs: dict) -> Iterator[Tuple[Any, str]]:
        """Role and text of each message in the request."""
        # ``messages`` may be a one-shot iterable; reading it must not use it up.
        kwargs["messages"] = messages = list(kwargs.get("messages") or [])
        for message in messages:
            yield _get(message, "role"), _text(_get(message, "content"))

    def record(self, response: Any) -> None:
        """Take in a response, or one part of a streamed one.

        Never raises: this runs inside the caller's request.
        """
        try:
            self._read(response)
        except Exception:
            logger.debug("Could not read OpenAI response", exc_info=True)

    def _read(self, response: Any) -> None:
        # The usage chunk of a stream has no choices, and arrives last.
        if usage := getattr(response, "usage", None):
            self._usage = usage
        for choice in getattr(response, "choices", None) or []:
            message = getattr(choice, "message", None) or getattr(choice, "delta", None)
            self._add_text(_completion_text(message))
            for tool_call in getattr(message, "tool_calls", None) or []:
                # A streamed tool call names its function in the first chunk only.
                if name := getattr(getattr(tool_call, "function", None), "name", None):
                    self._tools.append(name)
            if reason := getattr(choice, "finish_reason", None):
                self._finish_reason = reason

    def _add_text(self, text: Any) -> None:
        # The event is cut to MAX_CONTENT_LENGTH, so a long stream need not be kept.
        if text and self._text_length < MAX_CONTENT_LENGTH:
            self._text.append(str(text))
            self._text_length += len(self._text[-1])

    def end(self, error: Optional[BaseException] = None) -> None:
        """Write what was collected to the span and close it. Safe to call twice."""
        if self._ended:
            return
        self._ended = True
        self.write(error)
        self.span.end()

    def write(self, error: Optional[BaseException] = None) -> None:
        """Write what was collected to the span, and leave it open."""
        span = self.span
        failure = error or self._failure
        try:
            text = "".join(self._text)
            if not text and self._tools:
                text = f"[Tool calls: {', '.join(self._tools)}]"
            if self._capture and (text or failure is None):
                content = (text or "[No content]")[:MAX_CONTENT_LENGTH]
                span.add_event(AIEvents.COMPLETION, {AIAttributes.COMPLETION_CONTENT: content})
            if self._finish_reason:
                span.set_attribute(AIAttributes.LLM_FINISH_REASON, self._finish_reason)

            tokens_in, tokens_out, total = extract_token_usage(self._usage)
            if tokens_in or tokens_out or total:
                span.set_attribute(AIAttributes.LLM_TOKENS_INPUT, tokens_in)
                span.set_attribute(AIAttributes.LLM_TOKENS_OUTPUT, tokens_out)
                span.set_attribute(AIAttributes.LLM_TOKENS_TOTAL, total or tokens_in + tokens_out)
                cache_write, cache_read = extract_cache_tokens(self._usage)
                if cache_write:
                    span.set_attribute(AIAttributes.LLM_TOKENS_CACHE_WRITE, cache_write)
                if cache_read:
                    span.set_attribute(AIAttributes.LLM_TOKENS_CACHE_READ, cache_read)

            if failure is None:
                span.set_status(Status(StatusCode.OK))
            else:
                span.set_status(Status(StatusCode.ERROR, str(failure)))
            if error is not None:
                span.record_exception(error)
        except Exception:
            logger.debug("Could not finish OpenAI span", exc_info=True)


class _ResponsesCall(_Call):
    """A traced Responses API call, whose request and reply have another shape."""

    def _prompts(self, kwargs: dict) -> Iterator[Tuple[Any, str]]:
        if instructions := kwargs.get("instructions"):
            yield "system", str(instructions)
        items = kwargs.get("input") or []
        if isinstance(items, str):
            items = [{"role": "user", "content": items}]
        for item in items:
            yield _input_item(item)

    def _read(self, response: Any) -> None:
        # Only the events of a stream have a type.
        kind = getattr(response, "type", None)
        if kind is None:
            self._read_reply(response)
        elif kind in ("response.output_text.delta", "response.refusal.delta"):
            self._add_text(response.delta)
        elif kind == "response.output_item.added":
            self._add_tool(response.item)
        elif kind in ("response.completed", "response.incomplete", "response.failed"):
            self._read_reply(response.response)
            # The last event. Callers often stop reading here, so do not wait for more.
            self.end()
        elif kind == "error":
            self._failure = getattr(response, "message", None) or kind

    def _read_reply(self, reply: Any) -> None:
        self._usage = _get(reply, "usage")
        error = _get(reply, "error")
        if error or _get(reply, "status") == "failed":
            self._failure = _get(error, "message") or "failed"
        # Why the reply was cut short, or else "completed".
        cut_short = _get(reply, "incomplete_details")
        self._finish_reason = _get(cut_short, "reason") or _get(reply, "status")
        if not self._model:
            # A stored prompt can name the model instead of the request.
            self.span.set_attribute(AIAttributes.MODEL_NAME, str(_get(reply, "model")))

        if output := _get(reply, "output"):
            # All of it, so it replaces what the stream has said so far.
            self._text, self._text_length, self._tools = [], 0, []
            for item in output:
                self._add_tool(item)
                if _get(item, "type") == "message":
                    for part in _get(item, "content") or []:
                        self._add_text(_get(part, "text") or _get(part, "refusal"))

    def _add_tool(self, item: Any) -> None:
        if tool := _tool_called(item):
            self._tools.append(tool)


class _TracedStreamBase:
    """Hands a stream through unchanged, ending the span when it is done.

    A stream has no result until it has been read, so the span stays open across the
    caller's loop and closes on exhaustion, on ``close()``, or when the stream is dropped.
    """

    def __init__(self, stream: Any, call: _Call) -> None:
        self._stream = stream
        self._call = call

    # Callers check ``isinstance(stream, openai.Stream)``; answer as the stream would.
    __class__ = property(lambda self: type(self._stream))  # type: ignore[assignment]

    def __getattr__(self, name: str) -> Any:
        if name == "_stream":  # not yet set: do not recurse looking for it
            raise AttributeError(name)
        return getattr(self._stream, name)

    def __del__(self) -> None:
        # Best effort only: a stream dropped unread may never be finalized.
        self._call.end()


class _TracedStream(_TracedStreamBase):
    """Sync stream: iteration and ``close()``."""

    def __iter__(self) -> "_TracedStream":
        return self

    def __next__(self) -> Any:
        try:
            chunk = next(self._stream)
        except StopIteration:
            self._call.end()
            raise
        except BaseException as error:
            self._call.end(error)
            raise
        self._call.record(chunk)
        return chunk

    def __enter__(self) -> "_TracedStream":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def close(self) -> None:
        self._call.end()
        self._stream.close()


class _TracedAsyncStream(_TracedStreamBase):
    """Async counterpart of :class:`_TracedStream`."""

    def __aiter__(self) -> "_TracedAsyncStream":
        return self

    async def __anext__(self) -> Any:
        try:
            chunk = await self._stream.__anext__()
        except StopAsyncIteration:
            self._call.end()
            raise
        except BaseException as error:
            self._call.end(error)
            raise
        self._call.record(chunk)
        return chunk

    async def __aenter__(self) -> "_TracedAsyncStream":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.close()

    async def close(self) -> None:
        self._call.end()
        await self._stream.close()


def _begin(traced: Type[_Call], resource: Any, kwargs: dict, caller: str) -> Optional[_Call]:
    """Open a span for this call, or None when it should go through untraced."""
    try:
        if not _already_traced(kwargs, caller):
            return traced(resource, kwargs)
        span = trace.get_current_span()
        if _model_name(span) == UNKNOWN_MODEL:
            # The Agents SDK reports no model when a call fails or its content is kept out.
            _set_model(span, resource, kwargs.get("model"))
    except Exception:
        logger.debug("Could not start OpenAI span", exc_info=True)
    return None


def _finish(call: _Call, kwargs: dict, result: Any, stream_wrapper: type) -> Any:
    """Close the span on a completion, or leave a stream to close it when read."""
    if kwargs.get("stream"):
        return stream_wrapper(result, call)
    call.record(result)
    call.end()
    return result


def _trace_create(original: Callable, traced: Type[_Call]) -> Callable:
    @functools.wraps(original)
    def create(self: Any, *args: Any, **kwargs: Any) -> Any:
        call = _begin(traced, self, kwargs, _caller_module())
        if call is None:
            return original(self, *args, **kwargs)
        try:
            result = original(self, *args, **kwargs)
        except BaseException as error:
            call.end(error)
            raise
        return _finish(call, kwargs, result, _TracedStream)

    return create


def _trace_async_create(original: Callable, traced: Type[_Call]) -> Callable:
    @functools.wraps(original)
    async def create(self: Any, *args: Any, **kwargs: Any) -> Any:
        call = _begin(traced, self, kwargs, _caller_module())
        if call is None:
            return await original(self, *args, **kwargs)
        try:
            result = await original(self, *args, **kwargs)
        except BaseException as error:
            call.end(error)
            raise
        return _finish(call, kwargs, result, _TracedAsyncStream)

    return create


class OpenAIIntegration(BaseIntegration):
    """OpenAI SDK integration: traces ``chat.completions`` and ``responses``, sync and async."""

    @property
    def framework_name(self) -> str:
        return "openai"

    def is_installed(self) -> bool:
        """Check if the OpenAI SDK is installed."""
        try:
            import openai.resources.chat.completions  # noqa: F401

            return True
        except ImportError:
            return False

    def _create_callback(self) -> dict:
        """Patch ``create`` and ``parse`` on both clients, returning the originals."""
        from openai.resources.chat.completions import AsyncCompletions, Completions

        patches = [
            (Completions, _trace_create, _Call),
            (AsyncCompletions, _trace_async_create, _Call),
        ]
        try:
            from openai.resources.responses import AsyncResponses, Responses

            patches += [
                (Responses, _trace_create, _ResponsesCall),
                (AsyncResponses, _trace_async_create, _ResponsesCall),
            ]
        except ImportError:
            logger.debug("No Responses API to trace: it needs openai 1.66 or newer")

        originals = {}
        for cls, wrap, traced in patches:
            for name in ("create", "parse"):
                # Before openai 1.92, chat completions have no ``parse`` of their own.
                if original := getattr(cls, name, None):
                    originals[cls, name] = original
                    setattr(cls, name, wrap(original, traced))
        return originals

    def disable(self) -> None:
        """Disable observation and put the clients' own methods back."""
        for (cls, name), original in (self._callback or {}).items():
            setattr(cls, name, original)
        super().disable()


# Singleton instance
_openai_integration = OpenAIIntegration()


def get_integration() -> OpenAIIntegration:
    """Get the singleton OpenAI integration instance."""
    return _openai_integration
