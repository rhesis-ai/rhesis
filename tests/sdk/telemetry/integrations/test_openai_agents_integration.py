"""Tests for the OpenAI Agents SDK integration.

These run real agents over a mocked HTTP transport, so the integration gets the traces and
spans the Agents SDK reports in production, and assert on the spans that come out.
"""

import asyncio
import json
import sys
from contextlib import suppress
from functools import partial

import httpx
import openai
import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from pydantic import BaseModel
from rhesis.telemetry.attributes import AIAttributes, AIEvents
from rhesis.telemetry.constants import ConversationContext
from rhesis.telemetry.context import set_llm_observation_active, set_tracing_disabled

from agents import (
    Agent,
    AgentsException,
    GuardrailFunctionOutput,
    OpenAIProvider,
    RunConfig,
    Runner,
    custom_span,
    function_tool,
    input_guardrail,
    output_guardrail,
    set_trace_processors,
)
from agents import trace as agents_trace
from rhesis.sdk.telemetry.integrations import get_all_integrations
from rhesis.sdk.telemetry.integrations.genai import DISABLE_CONTENT_CAPTURE_ENV
from rhesis.sdk.telemetry.integrations.openai import OpenAIIntegration
from rhesis.sdk.telemetry.integrations.openai_agents import OpenAIAgentsIntegration

MODEL = "gpt-6-luna"
QUESTION = "How long do I have to return this?"
WORKFLOW = "function.openai_agents.workflow"


def _next_call(body: dict) -> str | None:
    """The model's next move: a tool it has not called yet, or None to answer."""
    said = json.dumps(body.get("input") or body["messages"])
    names = [(tool.get("function") or tool)["name"] for tool in body.get("tools") or []]
    return next((name for name in names if f'"{name}"' not in said), None)


def _response(body: dict, call: str | None) -> dict:
    """What the Responses API sends back: a tool call, or the agent's instructions as text."""
    if call:
        item = {"type": "function_call", "call_id": f"call_{call}", "name": call, "arguments": "{}"}
    else:
        text = {"type": "output_text", "text": body["instructions"], "annotations": []}
        item = {"type": "message", "id": "msg_1", "role": "assistant", "content": [text]}
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 1,
        "model": body["model"],
        "instructions": body["instructions"],
        "status": "completed",
        "output": [{**item, "status": "completed"}],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": {
            "input_tokens": 100,
            "input_tokens_details": {"cached_tokens": 40, "cache_write_tokens": 0},
            "output_tokens": 25,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 125,
        },
    }


def _completion(body: dict, call: str | None) -> dict:
    """The same from the Chat Completions API. Its stream is this in one chunk."""
    message = {"role": "assistant", "content": None if call else body["messages"][0]["content"]}
    if call:
        function = {"name": call, "arguments": "{}"}
        message["tool_calls"] = [
            {"index": 0, "id": f"call_{call}", "type": "function", "function": function}
        ]
    streamed = bool(body.get("stream"))
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion.chunk" if streamed else "chat.completion",
        "created": 1,
        "model": body["model"],
        "choices": [
            {
                "index": 0,
                "delta" if streamed else "message": message,
                "finish_reason": "tool_calls" if call else "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 100,
            "prompt_tokens_details": {"cached_tokens": 40},
            "completion_tokens": 25,
            "total_tokens": 125,
        },
    }


def _respond(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    responses_api = request.url.path.endswith("/responses")
    reply = (_response if responses_api else _completion)(body, _next_call(body))
    if not body.get("stream"):
        return httpx.Response(200, json=reply)
    if responses_api:
        reply = {"type": "response.completed", "sequence_number": 1, "response": reply}
    return httpx.Response(
        200,
        content=f"data: {json.dumps(reply)}\n\ndata: [DONE]\n\n".encode(),
        headers={"content-type": "text/event-stream"},
    )


def _fail(request: httpx.Request) -> httpx.Response:
    return httpx.Response(500, json={"error": {"message": "No capacity"}})


def _ask(
    agent: Agent,
    question=QUESTION,
    *,
    streamed=False,
    handler=_respond,
    client_type=openai.AsyncOpenAI,
    use_responses=True,
    **settings,
):
    """Run an agent by the name of its model, as an app would, against ``handler``.

    The run's config is its context too, for guardrails that run an agent of their own.
    """
    client = client_type(
        api_key="test",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )
    provider = OpenAIProvider(openai_client=client, use_responses=use_responses)
    config = RunConfig(model_provider=provider, **settings)

    async def run():
        if not streamed:
            return await Runner.run(agent, question, context=config, run_config=config)
        result = Runner.run_streamed(agent, question, context=config, run_config=config)
        async for _ in result.stream_events():
            pass
        return result

    return asyncio.run(run())


def _agent(name: str = "billing", says: str = "30 days.", **settings) -> Agent:
    return Agent(name=name, instructions=says, model=MODEL, **settings)


@function_tool
def refund_window() -> str:
    """How long a customer can return an order."""
    with custom_span("read_policy", {"page": 4}):
        with trace.get_tracer("app").start_as_current_span("function.find_number"):
            return "30 days"


def _support() -> Agent:
    """An agent that hands over to another, which looks something up: three model calls."""
    return _agent("triage", "Hand over.", handoffs=[_agent(tools=[refund_window])])


@pytest.fixture
def spans(monkeypatch):
    """Enable the integration against a private provider; yield the span exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    # The global provider can only be set once per process, and other tests own it.
    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)
    # Drops the SDK's own processor, which would send these runs to OpenAI.
    set_trace_processors([])

    integration = OpenAIAgentsIntegration()
    assert integration.enable()
    yield exporter
    integration.disable()


@pytest.fixture
def openai_integration():
    """Bare ``auto_instrument()`` turns this on too, and the SDK calls the client it patches."""
    integration = OpenAIIntegration()
    assert integration.enable()
    yield
    integration.disable()


def _in_order(exporter: InMemorySpanExporter) -> list:
    return sorted(exporter.get_finished_spans(), key=lambda span: (span.start_time, -span.end_time))


def _named(exporter: InMemorySpanExporter, name: str) -> list:
    return [span for span in _in_order(exporter) if span.name == name]


def _outline(exporter: InMemorySpanExporter) -> list[str]:
    """The name of every span, indented under that of its parent."""
    depths, lines = {}, []
    for span in _in_order(exporter):
        depth = depths[span.parent.span_id] + 1 if span.parent else 0
        depths[span.context.span_id] = depth
        lines.append("  " * depth + span.name)
    return lines


both_apis = pytest.mark.parametrize("use_responses", [True, False])
streamed_or_not = pytest.mark.parametrize("streamed", [False, True])


@both_apis
@streamed_or_not
def test_every_model_call_is_recorded(spans, use_responses, streamed):
    """The SDK reports its default model, which uses the Responses API, as another span type."""
    result = _ask(_support(), streamed=streamed, use_responses=use_responses)
    assert result.final_output == "30 days."

    calls = _named(spans, "ai.llm.invoke")
    assert [span.events[-1].attributes[AIAttributes.COMPLETION_CONTENT] for span in calls] == [
        "[Tool calls: transfer_to_billing]",
        "[Tool calls: refund_window]",
        "30 days.",
    ]
    prompts = calls[-1].events[:-1]
    assert [event.attributes[AIAttributes.PROMPT_CONTENT] for event in prompts] == [
        "30 days.",
        QUESTION,
        "[Tool calls: transfer_to_billing]",
        '{"assistant": "billing"}',
        "[Tool calls: refund_window]",
        "30 days",
    ]
    for span in calls:
        assert (
            span.attributes.items()
            >= {
                AIAttributes.MODEL_NAME: MODEL,
                AIAttributes.MODEL_PROVIDER: "openai",
                AIAttributes.LLM_TOKENS_INPUT: 60,
                AIAttributes.LLM_TOKENS_CACHE_READ: 40,
                AIAttributes.LLM_TOKENS_OUTPUT: 25,
                AIAttributes.LLM_TOKENS_TOTAL: 125,
            }.items()
        )


@both_apis
@streamed_or_not
def test_model_calls_are_counted_once_next_to_the_openai_integration(
    spans, openai_integration, use_responses, streamed
):
    _ask(_support(), streamed=streamed, use_responses=use_responses)
    assert len(_named(spans, "ai.llm.invoke")) == 3


@pytest.mark.parametrize("handler", [_respond, _fail])
@streamed_or_not
def test_the_openai_integration_names_a_model_the_sdk_does_not(
    spans, openai_integration, handler, streamed
):
    """The SDK reports none for a call that fails, nor for any once its content is kept out."""
    azure = partial(
        openai.AsyncAzureOpenAI, azure_endpoint="https://test.openai.azure.com", api_version="v1"
    )
    settings = {"client_type": azure, "trace_include_sensitive_data": False}
    with suppress(openai.APIError):
        _ask(_agent(), handler=handler, streamed=streamed, **settings)

    (call,) = _named(spans, "ai.llm.invoke")
    assert call.attributes[AIAttributes.MODEL_NAME] == MODEL
    assert call.attributes[AIAttributes.MODEL_PROVIDER] == "azure"
    assert not call.events


@streamed_or_not
def test_a_run_is_one_trace_together_with_the_apps_own_spans(spans, streamed):
    with trace.get_tracer("app").start_as_current_span("function.answer"):
        _ask(_support(), streamed=streamed)

    assert _outline(spans) == [
        "function.answer",
        f"  {WORKFLOW}",
        "    ai.agent.invoke",
        "      ai.llm.invoke",
        "      ai.agent.handoff",
        "    ai.agent.invoke",
        "      ai.llm.invoke",
        "      ai.tool.invoke",
        "        function.read_policy",
        "          function.find_number",
        "      ai.llm.invoke",
    ]
    # Only a root says what was asked and answered, and here the app's own span is the root.
    (workflow,) = _named(spans, WORKFLOW)
    assert ConversationContext.SpanAttributes.CONVERSATION_INPUT not in workflow.attributes


def test_a_workflow_of_several_runs_is_one_trace(spans):
    with agents_trace("Trip"):
        _ask(_agent("planner", "Paris."), "Where to?")
        _ask(_agent("writer", "Bon voyage."), "Write about Paris.")

    assert _outline(spans) == [WORKFLOW, *["  ai.agent.invoke", "    ai.llm.invoke"] * 2]
    (workflow,) = _named(spans, WORKFLOW)
    assert workflow.attributes == {
        AIAttributes.FUNCTION_NAME: "Trip",
        AIAttributes.AGENT_NAME: "planner",
        ConversationContext.SpanAttributes.CONVERSATION_INPUT: "Where to?",
        ConversationContext.SpanAttributes.CONVERSATION_OUTPUT: "Bon voyage.",
    }


def test_spans_say_what_each_step_was_given_and_did(spans):
    _ask(_support())

    (handoff,), (tool,) = _named(spans, "ai.agent.handoff"), _named(spans, "ai.tool.invoke")
    assert handoff.attributes == {
        AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_AGENT_HANDOFF,
        AIAttributes.AGENT_HANDOFF_FROM: "triage",
        AIAttributes.AGENT_HANDOFF_TO: "billing",
    }
    assert tool.attributes[AIAttributes.TOOL_NAME] == "refund_window"
    assert [dict(event.attributes) for event in tool.events] == [
        {AIAttributes.TOOL_INPUT_CONTENT: "{}"},
        {AIAttributes.TOOL_OUTPUT_CONTENT: "30 days"},
    ]
    assert [
        [span.attributes.get(key) for key in ("ai.agent.name", "ai.agent.input", "ai.agent.output")]
        for span in _named(spans, "ai.agent.invoke")
    ] == [["triage", QUESTION, None], ["billing", QUESTION, "30 days."]]
    (custom,) = _named(spans, "function.read_policy")
    assert custom.attributes[AIAttributes.FUNCTION_KWARGS] == '{"page": 4}'


def test_content_is_left_out_when_capture_is_off(spans, monkeypatch):
    monkeypatch.setenv(DISABLE_CONTENT_CAPTURE_ENV, "true")
    _ask(_support())

    recorded = spans.get_finished_spans()
    assert not any(span.events for span in recorded)
    content = {"function.kwargs", "ai.agent.input", "ai.agent.output"}
    content |= {"rhesis.conversation.input", "rhesis.conversation.output"}
    assert not any(content & set(span.attributes) for span in recorded)
    assert len(_named(spans, "ai.llm.invoke")) == 3


def test_a_model_call_keeps_its_tokens_without_its_content(spans):
    """The SDK has a switch of its own to leave content out."""
    _ask(_agent(), trace_include_sensitive_data=False)

    (call,) = _named(spans, "ai.llm.invoke")
    assert not call.events
    assert call.attributes[AIAttributes.LLM_TOKENS_TOTAL] == 125


def test_an_agent_inside_a_guardrail_is_not_the_one_that_was_asked(spans):
    @output_guardrail
    async def is_polite(context, agent, answer):
        await Runner.run(_agent("checker", "Polite."), answer, run_config=context.context)
        return GuardrailFunctionOutput(output_info=None, tripwire_triggered=False)

    _ask(_agent(output_guardrails=[is_polite]))

    assert _outline(spans) == [
        WORKFLOW,
        "  ai.agent.invoke",
        "    ai.llm.invoke",
        "    ai.guardrail",
        "      ai.agent.invoke",
        "        ai.llm.invoke",
    ]
    (guardrail,) = _named(spans, "ai.guardrail")
    assert guardrail.attributes[AIAttributes.GUARDRAIL_TYPE] == "is_polite"
    assert guardrail.attributes[AIAttributes.GUARDRAIL_RESULT] == "passed"
    (workflow,) = _named(spans, WORKFLOW)
    assert workflow.attributes[AIAttributes.AGENT_NAME] == "billing"
    asked = workflow.attributes[ConversationContext.SpanAttributes.CONVERSATION_INPUT]
    assert asked == QUESTION


@input_guardrail
async def _off_topic(context, agent, question):
    return GuardrailFunctionOutput(output_info=None, tripwire_triggered=True)


class _Policy(BaseModel):
    days: int


@pytest.mark.parametrize(
    ("settings", "handler", "failure"),
    [
        ({}, _fail, "No capacity"),
        ({"output_type": _Policy}, _respond, "Invalid JSON"),
        ({"input_guardrails": [_off_topic]}, _respond, "Guardrail tripwire triggered"),
    ],
    ids=["model", "malformed answer", "guardrail"],
)
@streamed_or_not
def test_what_stops_a_run_fails_its_trace(spans, settings, handler, failure, streamed):
    with pytest.raises((AgentsException, openai.APIError)):
        _ask(_agent(**settings), handler=handler, streamed=streamed)

    (workflow,), (agent,) = _named(spans, WORKFLOW), _named(spans, "ai.agent.invoke")
    for span in (workflow, agent):
        assert span.status.status_code is StatusCode.ERROR
        assert failure in span.status.description
    assert agent.status.description.startswith(agent.attributes[AIAttributes.ERROR_TYPE])


def test_a_tool_that_fails_does_not_fail_the_run(spans):
    @function_tool
    def look_up() -> str:
        """Look up an order."""
        raise ValueError("No database")

    _ask(_agent(tools=[look_up]))

    (tool,), (workflow,) = _named(spans, "ai.tool.invoke"), _named(spans, WORKFLOW)
    assert tool.status.status_code is StatusCode.ERROR
    assert tool.attributes[AIAttributes.ERROR_TYPE] == "Error running tool (non-fatal)"
    assert workflow.status.status_code is StatusCode.OK


def test_a_run_resumed_after_an_approval_is_one_trace(spans):
    """The SDK reports no workflow for it, and can run the approved tool before the agent."""

    @function_tool(needs_approval=True)
    def refund() -> str:
        """Refund an order."""
        return "Refunded"

    agent = _agent(says="Done.", tools=[refund])
    state = _ask(agent).to_state()
    (tool,) = _named(spans, "ai.tool.invoke")
    assert [event.name for event in tool.events] == [AIEvents.TOOL_INPUT]

    spans.clear()
    (approval,) = state.get_interruptions()
    state.approve(approval)
    _ask(agent, state)

    assert [line for line in _outline(spans) if not line.startswith(" ")] == [WORKFLOW]
    (workflow,) = _named(spans, WORKFLOW)
    answer = workflow.attributes[ConversationContext.SpanAttributes.CONVERSATION_OUTPUT]
    assert answer == "Done."


@pytest.mark.parametrize(
    ("switch", "recorded"),
    [(set_tracing_disabled, []), (set_llm_observation_active, [WORKFLOW, "  ai.agent.invoke"])],
)
def test_what_is_turned_off_or_observed_already_is_left_out(spans, switch, recorded):
    switch(True)
    try:
        _ask(_agent())
    finally:
        switch(False)
    assert _outline(spans) == recorded


def test_nothing_is_recorded_once_disabled(spans):
    """The SDK keeps the processor, so a second one must not go on recording."""
    second = OpenAIAgentsIntegration()
    assert second.enable()
    second.disable()

    _ask(_agent())
    assert len(_named(spans, WORKFLOW)) == 1


def test_auto_instrument_finds_it_without_importing_agents(monkeypatch):
    """An app can have a package of its own by that name."""
    monkeypatch.setitem(sys.modules, "agents", None)
    assert get_all_integrations()["openai_agents"].is_installed()
