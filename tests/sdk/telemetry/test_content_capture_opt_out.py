"""``RHESIS_DISABLE_CONTENT_CAPTURE`` keeps the decorators' spans free of the call's content.

With it set, ``@observe`` and ``@endpoint`` spans keep their name, status, counts and timing,
but no arguments, results, tool arguments, retrieved documents or turn input and output.
Unset, they record everything as before.
"""

import json
from unittest.mock import MagicMock

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.constants import ConversationContext
from rhesis.telemetry.context import set_conversation_mapped_input, set_root_trace_id

from rhesis.sdk.decorators import _state as decorators_state
from rhesis.sdk.decorators import observe
from rhesis.sdk.decorators.direct_call import recording_turn
from rhesis.sdk.telemetry import Tracer

MARKER = "SECRET-CONTENT-7f3a"
DISABLE = "RHESIS_DISABLE_CONTENT_CAPTURE"
INPUT = ConversationContext.SpanAttributes.CONVERSATION_INPUT
OUTPUT = ConversationContext.SpanAttributes.CONVERSATION_OUTPUT


@pytest.fixture
def traced():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = Tracer.__new__(Tracer)
    tracer.tracer = provider.get_tracer("test")
    yield tracer, exporter
    set_root_trace_id(None)
    set_conversation_mapped_input(None)


@pytest.fixture(params=[False, True], ids=["capture_on", "capture_off"])
def capture_off(request, monkeypatch):
    if request.param:
        monkeypatch.setenv(DISABLE, "true")
    else:
        monkeypatch.delenv(DISABLE, raising=False)
    return request.param


def _dump(span) -> str:
    """Everything a span carries besides its name, as one string."""
    events = [(event.name, dict(event.attributes or {})) for event in span.events]
    return json.dumps([dict(span.attributes or {}), events], default=str)


def _only_span(exporter):
    (span,) = exporter.get_finished_spans()
    return span


def _assert_marker(span, capture_off):
    if capture_off:
        assert MARKER not in _dump(span)
    else:
        assert MARKER in _dump(span)


def test_observe_records_arguments_and_result_only_when_capture_is_on(
    traced, capture_off, monkeypatch
):
    tracer, exporter = traced
    client = MagicMock(is_disabled=False, _tracer=tracer)
    monkeypatch.setattr(decorators_state, "_default_client", client)

    @observe()
    def answer(question, *, tone):
        return f"reply to {question}"

    assert answer(MARKER, tone=MARKER) == f"reply to {MARKER}"

    span = _only_span(exporter)
    attributes = span.attributes
    assert span.name == "function.answer"
    assert attributes[AIAttributes.FUNCTION_ARGS_COUNT] == 1
    assert attributes[AIAttributes.FUNCTION_KWARGS_COUNT] == 1
    for name in (
        AIAttributes.FUNCTION_ARGS,
        AIAttributes.FUNCTION_KWARGS,
        AIAttributes.FUNCTION_RESULT,
        AIAttributes.FUNCTION_RESULT_PREVIEW,
    ):
        assert (name in attributes) is not capture_off
    _assert_marker(span, capture_off)


def test_tool_arguments_are_recorded_only_when_capture_is_on(traced, capture_off):
    tracer, exporter = traced

    def lookup(order):
        return {"status": MARKER}

    tracer.trace_execution(
        "lookup",
        lookup,
        (MARKER,),
        {},
        span_name="ai.tool.invoke",
        extra_attributes={AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_TOOL_INVOKE},
    )

    span = _only_span(exporter)
    assert span.attributes[AIAttributes.OPERATION_TYPE] == AIAttributes.OPERATION_TOOL_INVOKE
    assert ("ai.tool.arguments" in span.attributes) is not capture_off
    _assert_marker(span, capture_off)


def test_retrieval_query_and_documents_are_recorded_only_when_capture_is_on(traced, capture_off):
    tracer, exporter = traced

    def search(query):
        return [f"document about {query}"]

    tracer.trace_execution(
        "search",
        search,
        (MARKER,),
        {},
        span_name="ai.retrieval",
        extra_attributes={AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_RETRIEVAL},
    )

    span = _only_span(exporter)
    events = {event.name for event in span.events}
    assert ("ai.retrieval.query" in events) is not capture_off
    assert ("ai.retrieval.results" in events) is not capture_off
    _assert_marker(span, capture_off)


def test_mapped_turn_input_is_recorded_only_when_capture_is_on(traced, capture_off):
    tracer, exporter = traced
    set_conversation_mapped_input(MARKER)

    tracer.trace_execution("chat", lambda: "ok", (), {})

    span = _only_span(exporter)
    assert (INPUT in span.attributes) is not capture_off
    _assert_marker(span, capture_off)


@pytest.mark.asyncio
async def test_an_async_call_records_content_only_when_capture_is_on(traced, capture_off):
    tracer, exporter = traced
    set_conversation_mapped_input(MARKER)

    async def chat(message):
        return f"echo {message}"

    await tracer.trace_execution_async("chat", chat, (MARKER,), {})

    span = _only_span(exporter)
    assert (INPUT in span.attributes) is not capture_off
    _assert_marker(span, capture_off)


def test_a_direct_endpoint_call_records_its_turn_only_when_capture_is_on(traced, capture_off):
    tracer, exporter = traced

    def chat(input: str):
        return {"output": f"echo {input}"}

    args = (MARKER,)
    traced_chat = recording_turn(chat, args, {}, None, None)
    tracer.trace_execution("chat", traced_chat, args, {})

    span = _only_span(exporter)
    assert (INPUT in span.attributes) is not capture_off
    assert (OUTPUT in span.attributes) is not capture_off
    _assert_marker(span, capture_off)


def test_exceptions_are_still_recorded_with_capture_off(traced, monkeypatch):
    tracer, exporter = traced
    monkeypatch.setenv(DISABLE, "1")

    def fail(question):
        raise ValueError("boom")

    with pytest.raises(ValueError):
        tracer.trace_execution("fail", fail, (MARKER,), {})

    span = _only_span(exporter)
    assert span.status.status_code.name == "ERROR"
    assert "boom" in span.status.description
    event = next(event for event in span.events if event.name == "exception")
    assert event.attributes["exception.type"] == "ValueError"
    assert event.attributes["exception.message"] == "boom"
    assert "exception.stacktrace" in event.attributes
    assert MARKER not in _dump(span)
