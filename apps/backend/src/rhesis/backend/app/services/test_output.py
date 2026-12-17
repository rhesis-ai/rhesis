"""Building and reading ``test_result.test_output`` (``rhesis.sdk.spec.TestOutput``).

A run records each turn from the endpoint's processed response; readers parse the stored
JSON once and ask the model.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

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
    OutputTurn,
    RunError,
    SentFile,
    StopReason,
    TestOutput,
    TurnSource,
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
    """An invoker failure (``ErrorResponse`` as a dict) as the turn records it."""
    message = result.get("output") or result.get("message") or result.get("error")
    content = result.get("response_content") or result.get("response_body")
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


def sent_file(file: Any) -> SentFile:
    """A file sent with a turn: a ``File`` row, or a file dict Penelope passed on."""
    if isinstance(file, dict):
        return SentFile(
            id=file.get("id") or None,
            filename=file.get("filename") or "file",
            content_type=file.get("content_type"),
        )
    return SentFile(id=file.id, filename=file.filename, content_type=file.content_type)


def _tool_calls(value: Any) -> Optional[List[Dict[str, Any]]]:
    if not value:
        return None
    calls = value if isinstance(value, list) else [value]
    return [call if isinstance(call, dict) else {"value": call} for call in calls]


def turn_of(
    index: int,
    source: TurnSource,
    text: str,
    response: Dict[str, Any],
    files: List[Any] = (),
    span_id: Optional[str] = None,
) -> Tuple[OutputTurn, List[Dict[str, Any]]]:
    """A sent turn from the endpoint's processed response, and the files it returned (stored
    as files on the result, never inline)."""
    sent = [sent_file(f) for f in files or []]
    if is_endpoint_failure(response):
        turn = OutputTurn(
            index=index,
            source=source,
            input=text,
            files=sent,
            span_id=span_id,
            error=failure_of(response),
        )
        return turn, []
    extra = {k: v for k, v in response.items() if k not in _RESPONSE_KEYS and v is not None}
    context = response.get("context")
    turn = OutputTurn(
        index=index,
        source=source,
        input=text,
        reply=extract_response_with_fallback(response),
        files=sent,
        span_id=span_id,
        context=normalize_context_to_list(context) if context else None,
        metadata=response.get("metadata") if isinstance(response.get("metadata"), dict) else None,
        tool_calls=_tool_calls(response.get("tool_calls")),
        fields=extra or None,
    )
    return turn, list(response.get("output_files") or [])


def given_turn(index: int, text: str, reply: str, span_id: Optional[str] = None) -> OutputTurn:
    return OutputTurn(
        index=index, source=TurnSource.GIVEN, input=text, reply=reply, span_id=span_id
    )


def endpoint_error(turn: OutputTurn, response: Dict[str, Any]) -> RunError:
    """The error of a run stopped by ``turn``'s failed call."""
    summary = summarize_endpoint_failure(response) or {}
    message = summary.get("summary") or (turn.error.message if turn.error else "")
    return RunError(
        kind=ErrorKind.ENDPOINT,
        message=message or "The endpoint call failed",
        turn_index=turn.index,
    )


def error_output(
    kind: ErrorKind,
    message: str,
    turns: Optional[List[OutputTurn]] = None,
    **fields: Any,
) -> TestOutput:
    """An output that stopped on an error before or around its conversation."""
    return TestOutput(
        turns=turns or [],
        stop_reason=StopReason.ERROR,
        error=RunError(kind=kind, message=message),
        **fields,
    )


def run_failure_output(
    message: str, error_type: Optional[str] = None, status_code: Optional[int] = None
) -> TestOutput:
    """A play that failed with no conversation left to record: a time limit, a crash, or an
    endpoint failure that outlasted its retries."""
    if not error_type:
        return error_output(ErrorKind.RUN, message)
    failure = EndpointFailure(message=message, error_type=error_type, status_code=status_code)
    return TestOutput(
        stop_reason=StopReason.ERROR,
        error=RunError(kind=ErrorKind.ENDPOINT, message=message, failure=failure),
    )


def with_error(output: TestOutput, kind: ErrorKind, message: str) -> TestOutput:
    """``output`` made an Error after it ran, e.g. a re-score that couldn't judge it. The turns
    and stop reason stay."""
    return output.model_copy(update={"error": RunError(kind=kind, message=message)})


def stored_output(value: Any) -> Optional[TestOutput]:
    """A stored ``test_output`` as the model, or None when there is none or it doesn't read."""
    if not isinstance(value, dict):
        return None
    try:
        return TestOutput.model_validate(value)
    except ValidationError:
        logger.warning("A stored test output does not read as TestOutput", exc_info=True)
        return None


def failure_summary(output: Optional[TestOutput]) -> Optional[Dict[str, Any]]:
    """``summarize_endpoint_failure``'s shape for an output's endpoint failure, or None."""
    failure = output.endpoint_failure() if output else None
    if failure is None:
        return None
    return {
        "summary": output.error.message,
        "message": failure.message,
        "status_code": failure.status_code,
    }


def search_text(value: Any) -> str:
    """What a stored output contributes to a result's searchable text."""
    output = stored_output(value)
    if output is None:
        return ""
    parts = [turn.input for turn in output.sent_turns] + [
        turn.reply for turn in output.sent_turns if turn.reply
    ]
    if output.error:
        parts.append(output.error.message)
    return " ".join(parts)
