"""``RHESIS_DISABLE_CONTENT_CAPTURE`` keeps the SDK agents' spans free of content.

With it set, the spans keep their name, status and other attributes, but no prompt, reasoning,
tool arguments, tool output, query or answer. Unset, they record everything as before.
"""

import json
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from rhesis.sdk.agents import _tool_tracing, base
from rhesis.sdk.agents.schemas import AgentResult, ToolResult
from rhesis.sdk.agents.tracing import TracingHandler
from rhesis.sdk.models.base import BaseLLM

MARKER = "SECRET-CONTENT-7f3a"
DISABLE = "RHESIS_DISABLE_CONTENT_CAPTURE"


@pytest.fixture
def exporter(monkeypatch):
    """Collects the spans of all three modules that write agent spans."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    monkeypatch.setattr(base, "_LLM_TRACER", tracer)
    monkeypatch.setattr(_tool_tracing, "_tracer", tracer)
    client = MagicMock()
    client._tracer.tracer = tracer
    monkeypatch.setattr("rhesis.sdk.decorators._state.get_default_client", lambda: client)
    monkeypatch.setattr("rhesis.sdk.decorators._state.is_client_disabled", lambda: False)
    return exporter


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
    return json.dumps([dict(span.attributes or {}), events, span.status.description], default=str)


def _only_span(exporter):
    (span,) = exporter.get_finished_spans()
    return span


def _agent(**generate):
    model = Mock(spec=BaseLLM)
    model.PROVIDER = "openai"
    model.model_name = "gpt-test"
    model.a_generate = AsyncMock(**generate)
    return base.BaseAgent(model=model, tools=[], verbose=False)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_llm_span(exporter, capture_off):
    response = {
        "reasoning": f"reasoning {MARKER}-completion",
        "action": "finish",
        "tool_calls": [],
        "final_answer": "ok",
    }

    await _agent(return_value=response)._get_llm_action(f"{MARKER}-prompt", iteration=3)

    span = _only_span(exporter)
    for content in ("prompt", "completion"):
        assert (f"{MARKER}-{content}" in _dump(span)) is not capture_off
    assert span.attributes["ai.model.name"] == "gpt-test"
    assert span.attributes["agent.iteration"] == 3
    assert span.attributes["agent.action"] == "finish"
    assert span.status.status_code == StatusCode.OK


@pytest.mark.unit
@pytest.mark.asyncio
async def test_llm_exception_is_recorded_either_way(exporter, capture_off):
    await _agent(side_effect=RuntimeError("connection reset"))._get_llm_action("hi", iteration=1)

    span = _only_span(exporter)
    (event,) = [event for event in span.events if event.name == "exception"]
    assert event.attributes["exception.message"] == "connection reset"
    assert span.status.status_code == StatusCode.ERROR
    assert span.status.description == "connection reset"


@pytest.mark.unit
@pytest.mark.parametrize("success", [True, False])
def test_tool_invoke_span(exporter, capture_off, success):
    result = ToolResult(
        tool_name="search",
        success=success,
        content=f"{MARKER}-output",
        error=None if success else f"{MARKER}-error",
    )

    with _tool_tracing.tool_invoke_span("search", "mcp", {"q": f"{MARKER}-input"}) as span:
        _tool_tracing.stamp_tool_result(span, result)

    span = _only_span(exporter)
    for content in ("input", "output") if success else ("input", "output", "error"):
        assert (f"{MARKER}-{content}" in _dump(span)) is not capture_off
    assert span.attributes["ai.tool.name"] == "search"
    assert span.attributes["ai.tool.type"] == "mcp"
    assert span.attributes["ai.tool.success"] is success
    assert span.status.status_code == (StatusCode.OK if success else StatusCode.ERROR)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handler_agent_span(exporter, capture_off):
    handler = TracingHandler(agent_name="researcher", model_name="gpt-test")

    await handler.on_agent_start(query=f"{MARKER}-query")
    await handler.on_agent_end(
        result=AgentResult(
            final_answer=f"{MARKER}-answer",
            iterations_used=1,
            max_iterations_reached=False,
            success=True,
        )
    )

    span = _only_span(exporter)
    for content in ("query", "answer"):
        assert (f"{MARKER}-{content}" in _dump(span)) is not capture_off
    assert span.attributes["ai.agent.name"] == "researcher"
    assert span.status.status_code == StatusCode.OK


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handler_tool_span(exporter, capture_off):
    handler = TracingHandler(agent_name="researcher", model_name="gpt-test")

    await handler.on_tool_start(tool_name="search", arguments={"q": f"{MARKER}-arguments"})
    await handler.on_tool_end(
        tool_name="search",
        result=ToolResult(tool_name="search", success=True, content=f"{MARKER}-output"),
    )

    span = _only_span(exporter)
    for content in ("arguments", "output"):
        assert (f"{MARKER}-{content}" in _dump(span)) is not capture_off
    assert span.attributes["ai.tool.name"] == "search"
    assert span.attributes["ai.tool.success"] is True


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handler_tool_error_is_recorded_either_way(exporter, capture_off):
    """The failure always shows; the tool's error text is its output, so it is content."""
    handler = TracingHandler(agent_name="researcher", model_name="gpt-test")

    await handler.on_tool_start(tool_name="search", arguments={})
    await handler.on_tool_end(
        tool_name="search",
        result=ToolResult(tool_name="search", success=False, error=f"{MARKER}-error"),
    )

    span = _only_span(exporter)
    assert (MARKER in _dump(span)) is not capture_off
    assert span.attributes["ai.tool.success"] is False
    assert span.status.status_code == StatusCode.ERROR
