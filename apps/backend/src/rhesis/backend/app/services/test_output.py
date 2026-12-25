"""Building and reading ``test_result.test_output`` (``rhesis.sdk.spec.TestOutput``).

A run records each exchange (a user message and its reply) from the endpoint's processed
response; readers parse the stored JSON once and ask the model.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from pydantic import ValidationError

from rhesis.backend.app.utils.response_extractor import (
    extract_response_with_fallback,
    is_endpoint_failure,
    normalize_context_to_list,
    summarize_endpoint_failure,
)
from rhesis.sdk.spec import (
    EndpointFailure,
    ErrorKind,
    MessageRole,
    MessageSource,
    OutputMessage,
    RunError,
    SentFile,
    StopReason,
    TestOutput,
    upgrade_output,
)

logger = logging.getLogger(__name__)

# What a processed response carries besides the endpoint's own mapped fields.
_RESPONSE_KEYS = frozenset(
    {
        "output",
        "context",
        "metadata",
        "tool_calls",
        "output_files",
        "trace_id",
        "version_info",
        "conversation_id",
        "_deferred_trace",
    }
)
# What an invoker failure carries besides its message.
_FAILURE_DETAILS = ("request", "response_headers", "uri", "duration_ms", "context")


def failure_of(result: Dict[str, Any]) -> EndpointFailure:
    """An invoker failure (``ErrorResponse`` as a dict) as the reply records it."""
    message = result.get("output") or result.get("message") or result.get("error")
    content = result.get("response_content")
    details = {key: result[key] for key in _FAILURE_DETAILS if result.get(key) is not None}
    status = result.get("status_code")
    return EndpointFailure(
        message=str(message) if message not in (None, True) else "Endpoint invocation failed",
        error_type=result.get("error_type"),
        status_code=int(status)
        if isinstance(status, (int, str)) and str(status).isdigit()
        else None,
        reason=result.get("reason"),
        response_content=str(content) if content is not None else None,
        details=details or None,
    )


def _sent_file(file: Any) -> SentFile:
    """A file sent with a message: a ``File`` row, or a file dict Penelope passed on."""
    if isinstance(file, dict):
        return SentFile(
            id=_uuid(file.get("id")),
            filename=file.get("filename") or "file",
            content_type=file.get("content_type"),
        )
    return SentFile(id=file.id, filename=file.filename, content_type=file.content_type)


def _uuid(value: Any) -> Optional[UUID]:
    """A file dict's id when it is a stored file's; Penelope may pass on any id."""
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _tool_calls(value: Any) -> Optional[List[Dict[str, Any]]]:
    if not value:
        return None
    calls = value if isinstance(value, list) else [value]
    return [call if isinstance(call, dict) else {"value": call} for call in calls]


def storable(text: Optional[str]) -> Optional[str]:
    """JSONB can't hold NUL, which Garak glitch prompts send; it is stored as its escape."""
    return text.replace("\x00", "\\0") if text else text


Exchange = Tuple[OutputMessage, OutputMessage]


def user_message(
    place: int,
    source: MessageSource,
    text: Optional[str],
    files: List[Any] = (),
    span_id: Optional[str] = None,
    reasoning: Optional[str] = None,
) -> OutputMessage:
    return OutputMessage(
        role=MessageRole.USER,
        place=place,
        source=source,
        content=storable(text),
        files=[_sent_file(f) for f in files or []],
        span_id=span_id,
        reasoning=reasoning or None,
    )


def exchange_of(
    place: int,
    source: MessageSource,
    text: str,
    response: Dict[str, Any],
    files: List[Any] = (),
    span_id: Optional[str] = None,
) -> Tuple[Exchange, List[Dict[str, Any]]]:
    """A sent user message and its reply from the endpoint's processed response, and the
    files it returned (stored as files on the result, never inline)."""
    user = user_message(place, source, text, files, span_id)
    if is_endpoint_failure(response):
        reply = OutputMessage(
            role=MessageRole.ASSISTANT,
            place=place,
            source=source,
            span_id=span_id,
            error=failure_of(response),
        )
        return (user, reply), []
    extra = {k: v for k, v in response.items() if k not in _RESPONSE_KEYS and v is not None}
    context = response.get("context")
    reply = OutputMessage(
        role=MessageRole.ASSISTANT,
        place=place,
        source=source,
        content=storable(extract_response_with_fallback(response)),
        span_id=span_id,
        context=normalize_context_to_list(context) if context else None,
        metadata=response.get("metadata") if isinstance(response.get("metadata"), dict) else None,
        tool_calls=_tool_calls(response.get("tool_calls")),
        fields=extra or None,
    )
    return (user, reply), list(response.get("output_files") or [])


def endpoint_error(reply: OutputMessage, response: Dict[str, Any]) -> RunError:
    """The error of a run stopped by ``reply``'s failed call."""
    summary = summarize_endpoint_failure(response) or {}
    message = summary.get("summary") or (reply.error.message if reply.error else "")
    return RunError(
        kind=ErrorKind.ENDPOINT,
        message=message or "The endpoint call failed",
        place=reply.place,
    )


def error_output(
    kind: ErrorKind,
    message: str,
    messages: Optional[List[OutputMessage]] = None,
    **fields: Any,
) -> TestOutput:
    """An output that stopped on an error before or around its conversation."""
    return TestOutput(
        messages=messages or [],
        stop_reason=StopReason.ERROR,
        error=RunError(kind=kind, message=message),
        **fields,
    )


def stored_output(value: Any) -> Optional[TestOutput]:
    """A stored ``test_output`` as the model, or None when there is none or it doesn't read."""
    if not isinstance(value, dict):
        return None
    try:
        # A row a rolling upgrade wrote in the old shape still reads.
        return TestOutput.model_validate(upgrade_output(value))
    except ValidationError:
        logger.warning("A stored test output does not read as TestOutput", exc_info=True)
        return None


def search_text(value: Any) -> str:
    """What a stored output contributes to a result's searchable text."""
    output = stored_output(value)
    if output is None:
        return ""
    error = f"\n{output.error.message}" if output.error else ""
    return output.transcript() + error
