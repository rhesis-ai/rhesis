"""``end_conversation`` marks the turn root of the call in progress, so the platform
judges the conversation without waiting for its quiet period."""

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from rhesis.telemetry.constants import ConversationContext
from rhesis.telemetry.context import set_root_trace_id

from rhesis.sdk import end_conversation
from rhesis.sdk.telemetry import Tracer

ENDED = ConversationContext.SpanAttributes.CONVERSATION_ENDED


@pytest.fixture
def traced():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = Tracer.__new__(Tracer)
    tracer.tracer = provider.get_tracer("test")
    yield tracer, exporter
    set_root_trace_id(None)


def _by_name(exporter):
    return {span.name: span for span in exporter.get_finished_spans()}


def test_marks_the_root_even_from_a_nested_call(traced):
    tracer, exporter = traced

    def tool():
        return end_conversation()

    def chat():
        return tracer.trace_execution("tool", tool, (), {}, span_name="ai.tool.invoke")

    assert tracer.trace_execution("chat", chat, (), {}) is True

    spans = _by_name(exporter)
    assert spans["function.chat"].attributes[ENDED] is True
    assert ENDED not in spans["ai.tool.invoke"].attributes


def test_a_call_that_does_not_end_it_carries_nothing(traced):
    tracer, exporter = traced

    tracer.trace_execution("chat", lambda: "hi", (), {})

    assert ENDED not in _by_name(exporter)["function.chat"].attributes


@pytest.mark.asyncio
async def test_marks_the_root_of_an_async_call(traced):
    tracer, exporter = traced

    async def chat():
        return end_conversation()

    assert await tracer.trace_execution_async("chat", chat, (), {}) is True
    assert _by_name(exporter)["function.chat"].attributes[ENDED] is True


def test_outside_a_traced_call_it_does_nothing():
    assert end_conversation() is False
