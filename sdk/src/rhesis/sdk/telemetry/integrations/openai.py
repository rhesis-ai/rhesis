"""OpenAI SDK integration.

Wraps ``chat.completions.create`` and ``.parse`` on the sync and async clients so a
direct call to the OpenAI API (or any OpenAI-compatible endpoint) is recorded as an
``ai.llm.invoke`` span, streamed or not, with no change to the calling code.
"""

import functools
import logging
import sys
from typing import Any, Callable, List, Optional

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


def _completion_text(message: Any) -> Any:
    """Assistant text, or ``refusal`` when content is empty (message and stream delta)."""
    content = getattr(message, "content", None)
    if content:
        return content
    refusal = getattr(message, "refusal", None)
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

    # Pydantic AI and Microsoft Agent Framework open their own model span and call the
    # client inside it.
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


class _Call:
    """One traced chat completion: its span, and what the response has said so far."""

    def __init__(self, resource: Any, kwargs: dict) -> None:
        model = str(kwargs.get("model") or "unknown")
        self._capture = content_capture_enabled()
        self._text: List[str] = []
        self._text_length = 0
        self._tools: List[str] = []
        self._usage: Any = None
        self._finish_reason: Optional[str] = None
        self._ended = False

        self.span = trace.get_tracer(__name__).start_span(
            AIOperationType.LLM_INVOKE.value, kind=SpanKind.CLIENT
        )
        self.span.set_attribute(AIAttributes.OPERATION_TYPE, AIAttributes.OPERATION_LLM_INVOKE)
        self.span.set_attribute(AIAttributes.MODEL_NAME, model)
        self.span.set_attribute(AIAttributes.LLM_REQUEST_TYPE, "chat")
        if provider := _provider(resource, model):
            self.span.set_attribute(AIAttributes.MODEL_PROVIDER, provider)

        if self._capture:
            # ``messages`` may be a one-shot iterable; reading it must not use it up.
            kwargs["messages"] = messages = list(kwargs.get("messages") or [])
            for message in messages:
                content = _text(_get(message, "content"))[:MAX_CONTENT_LENGTH]
                self.span.add_event(
                    AIEvents.PROMPT,
                    {
                        AIAttributes.PROMPT_ROLE: str(_get(message, "role") or "user"),
                        AIAttributes.PROMPT_CONTENT: content,
                    },
                )

    def record(self, response: Any) -> None:
        """Take in a completion, or one chunk of a streamed one.

        Never raises: this runs inside the caller's request.
        """
        try:
            # The usage chunk of a stream has no choices, and arrives last.
            if usage := getattr(response, "usage", None):
                self._usage = usage
            for choice in getattr(response, "choices", None) or []:
                message = getattr(choice, "message", None) or getattr(choice, "delta", None)
                content = _completion_text(message)
                # The event is cut to MAX_CONTENT_LENGTH, so a long stream need not be kept.
                if content and self._text_length < MAX_CONTENT_LENGTH:
                    self._text.append(str(content))
                    self._text_length += len(self._text[-1])
                for tool_call in getattr(message, "tool_calls", None) or []:
                    # A streamed tool call names its function in the first chunk only.
                    if name := getattr(getattr(tool_call, "function", None), "name", None):
                        self._tools.append(name)
                if reason := getattr(choice, "finish_reason", None):
                    self._finish_reason = reason
        except Exception:
            logger.debug("Could not read OpenAI response", exc_info=True)

    def end(self, error: Optional[BaseException] = None) -> None:
        """Write what was collected to the span and close it. Safe to call twice."""
        if self._ended:
            return
        self._ended = True
        span = self.span
        try:
            text = "".join(self._text)
            if not text and self._tools:
                text = f"[Tool calls: {', '.join(self._tools)}]"
            if self._capture and (text or error is None):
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

            if error is None:
                span.set_status(Status(StatusCode.OK))
            else:
                span.set_status(Status(StatusCode.ERROR, str(error)))
                span.record_exception(error)
        except Exception:
            logger.debug("Could not finish OpenAI span", exc_info=True)
        finally:
            span.end()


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


def _begin(resource: Any, kwargs: dict, caller: str) -> Optional[_Call]:
    """Open a span for this call, or None when it should go through untraced."""
    try:
        return None if _already_traced(kwargs, caller) else _Call(resource, kwargs)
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


def _trace_create(original: Callable) -> Callable:
    @functools.wraps(original)
    def create(self: Any, *args: Any, **kwargs: Any) -> Any:
        call = _begin(self, kwargs, _caller_module())
        if call is None:
            return original(self, *args, **kwargs)
        try:
            result = original(self, *args, **kwargs)
        except BaseException as error:
            call.end(error)
            raise
        return _finish(call, kwargs, result, _TracedStream)

    return create


def _trace_async_create(original: Callable) -> Callable:
    @functools.wraps(original)
    async def create(self: Any, *args: Any, **kwargs: Any) -> Any:
        call = _begin(self, kwargs, _caller_module())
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
    """OpenAI SDK integration: traces ``chat.completions`` calls, sync and async."""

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

        originals = {}
        for cls, wrap in ((Completions, _trace_create), (AsyncCompletions, _trace_async_create)):
            for name in ("create", "parse"):
                originals[cls, name] = getattr(cls, name)
                setattr(cls, name, wrap(originals[cls, name]))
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
