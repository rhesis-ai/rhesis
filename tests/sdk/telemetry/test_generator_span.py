"""A sync generator's span stays open until the caller finishes reading it."""

import logging
import time

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from rhesis.telemetry.context import get_root_trace_id, set_root_trace_id

from rhesis.sdk.telemetry.tracer import Tracer


@pytest.fixture
def traced():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = Tracer.__new__(Tracer)
    tracer.tracer = provider.get_tracer("test")
    set_root_trace_id(None)
    yield tracer, exporter
    set_root_trace_id(None)


def _spans(exporter):
    return {span.name: span for span in exporter.get_finished_spans()}


def _ended_span_warnings(caplog):
    return [record.message for record in caplog.records if "ended span" in record.message.lower()]


def test_finished_sync_generator_span_is_ok_and_covers_the_stream(traced, caplog):
    tracer, exporter = traced
    marker = []

    def stream():
        yield "a"
        marker.append(time.time_ns())

        def inner():
            return "child"

        tracer.trace_execution("inner", inner, (), {})
        yield "b"

    with caplog.at_level(logging.WARNING):
        result = tracer.trace_execution("stream", stream, (), {})
        # The trace stays the current root until the stream is read.
        assert get_root_trace_id() is not None
        assert list(result) == ["a", "b"]

    spans = _spans(exporter)
    parent = spans["function.stream"]
    child = spans["function.inner"]
    assert parent.status.status_code == StatusCode.OK
    assert parent.attributes["function.output_chunks"] == 2
    assert parent.end_time > marker[0]
    assert child.parent.span_id == parent.context.span_id
    assert get_root_trace_id() is None
    assert _ended_span_warnings(caplog) == []


def test_failing_sync_generator_span_records_the_error(traced, caplog):
    tracer, exporter = traced

    def stream():
        yield "a"
        raise ValueError("boom")

    with caplog.at_level(logging.WARNING):
        result = tracer.trace_execution("stream", stream, (), {})
        with pytest.raises(ValueError, match="boom"):
            list(result)

    span = _spans(exporter)["function.stream"]
    assert span.status.status_code == StatusCode.ERROR
    assert [event.name for event in span.events] == ["exception"]
    assert get_root_trace_id() is None
    assert _ended_span_warnings(caplog) == []


def test_sync_call_error_records_a_single_exception_event(traced, caplog):
    tracer, exporter = traced

    def boom():
        raise ValueError("boom")

    with caplog.at_level(logging.WARNING):
        with pytest.raises(ValueError, match="boom"):
            tracer.trace_execution("boom", boom, (), {})

    span = _spans(exporter)["function.boom"]
    assert span.status.status_code == StatusCode.ERROR
    assert span.status.description == "ValueError: boom"
    assert [event.name for event in span.events] == ["exception"]
    assert get_root_trace_id() is None
    assert _ended_span_warnings(caplog) == []


def test_breaking_out_of_the_stream_lets_the_next_call_start_a_trace(traced):
    tracer, exporter = traced

    def stream():
        yield "a"
        yield "b"

    def later():
        return "ok"

    for _chunk in tracer.trace_execution("stream", stream, (), {}):
        assert get_root_trace_id() is not None
        break

    assert get_root_trace_id() is None
    tracer.trace_execution("later", later, (), {})
    spans = _spans(exporter)
    assert spans["function.stream"].context.trace_id != spans["function.later"].context.trace_id


def test_closing_a_partial_stream_lets_the_next_call_start_a_trace(traced):
    tracer, exporter = traced

    def stream():
        yield "a"
        yield "b"

    def later():
        return "ok"

    gen = tracer.trace_execution("stream", stream, (), {})
    assert next(gen) == "a"
    assert get_root_trace_id() is not None
    gen.close()
    assert get_root_trace_id() is None
    tracer.trace_execution("later", later, (), {})
    spans = _spans(exporter)
    assert spans["function.stream"].context.trace_id != spans["function.later"].context.trace_id


@pytest.mark.asyncio
async def test_async_call_error_records_a_single_exception_event(traced, caplog):
    tracer, exporter = traced

    async def boom():
        raise ValueError("boom")

    with caplog.at_level(logging.WARNING):
        with pytest.raises(ValueError, match="boom"):
            await tracer.trace_execution_async("boom", boom, (), {})

    span = _spans(exporter)["function.boom"]
    assert span.status.status_code == StatusCode.ERROR
    assert span.status.description == "ValueError: boom"
    assert [event.name for event in span.events] == ["exception"]
    assert get_root_trace_id() is None
    assert _ended_span_warnings(caplog) == []
