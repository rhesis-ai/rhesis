"""Tests for the OpenAI SDK integration.

These drive real ``openai`` clients over a mocked HTTP transport, so the patched
``chat.completions.create`` sees the same completion, stream and error objects it
would in production, and assert on the spans that come out.
"""

import asyncio
import json
from contextlib import AsyncExitStack
from types import SimpleNamespace

import httpx
import openai
import pytest
from openai.resources.chat.completions import AsyncCompletions, Completions
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from rhesis.telemetry.attributes import AIAttributes, AIEvents
from rhesis.telemetry.context import set_llm_observation_active

from rhesis.sdk.telemetry.integrations import get_all_integrations
from rhesis.sdk.telemetry.integrations.genai import DISABLE_CONTENT_CAPTURE_ENV
from rhesis.sdk.telemetry.integrations.openai import (
    OpenAIIntegration,
    _provider,
    get_integration,
)

MESSAGES = [
    {"role": "system", "content": "Be brief."},
    {"role": "user", "content": "Say hello"},
]

COMPLETION = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "created": 1,
    "model": "gpt-4o-mini",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Hello there"},
            "finish_reason": "stop",
        }
    ],
    "usage": {
        "prompt_tokens": 100,
        "completion_tokens": 5,
        "total_tokens": 105,
        "prompt_tokens_details": {"cached_tokens": 40},
    },
}

TOOL_CALL_COMPLETION = {
    **COMPLETION,
    "choices": [
        {
            "index": 0,
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": "{}"},
                    }
                ],
            },
            "finish_reason": "tool_calls",
        }
    ],
}


def _chunk(delta=None, finish_reason=None, usage=None) -> str:
    body = {
        "id": "chatcmpl-1",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "gpt-4o-mini",
        # The usage chunk carries no choices, as the API sends it.
        "choices": []
        if usage
        else [{"index": 0, "delta": delta or {}, "finish_reason": finish_reason}],
    }
    if usage:
        body["usage"] = usage
    return f"data: {json.dumps(body)}\n\n"


STREAM = (
    _chunk({"role": "assistant", "content": "Hel"})
    + _chunk({"content": "lo"})
    + _chunk(finish_reason="stop")
    + _chunk(usage={"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9})
    + "data: [DONE]\n\n"
)


def _respond(request: httpx.Request) -> httpx.Response:
    if json.loads(request.content).get("stream"):
        return httpx.Response(
            200, content=STREAM.encode(), headers={"content-type": "text/event-stream"}
        )
    return httpx.Response(200, json=COMPLETION)


def _http(handler=_respond) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _client(handler=_respond) -> openai.OpenAI:
    return openai.OpenAI(api_key="test", http_client=_http(handler), max_retries=0)


def _async_client() -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(
        api_key="test",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_respond)),
        max_retries=0,
    )


def _langchain_model(handler=_respond):
    transport = httpx.MockTransport(handler)
    return pytest.importorskip("langchain_openai").ChatOpenAI(
        model="gpt-4o-mini",
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(transport=transport),
        http_async_client=httpx.AsyncClient(transport=transport),
    )


@pytest.fixture
def spans(monkeypatch):
    """Enable the integration against a private provider; yield the span exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    # The global provider can only be set once per process, and other tests own it.
    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)

    integration = OpenAIIntegration()
    assert integration.enable()
    yield exporter
    integration.disable()


def _only(exporter: InMemorySpanExporter):
    (span,) = exporter.get_finished_spans()
    return span


def _events(span, name: str) -> list[dict]:
    return [dict(event.attributes) for event in span.events if event.name == name]


def test_completion_is_traced(spans):
    result = _client().chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)

    assert result.choices[0].message.content == "Hello there"
    span = _only(spans)
    assert span.name == "ai.llm.invoke"
    assert span.status.status_code == StatusCode.OK
    assert span.end_time >= span.start_time
    assert span.attributes[AIAttributes.OPERATION_TYPE] == AIAttributes.OPERATION_LLM_INVOKE
    assert span.attributes[AIAttributes.MODEL_NAME] == "gpt-4o-mini"
    assert span.attributes[AIAttributes.MODEL_PROVIDER] == "openai"
    assert span.attributes[AIAttributes.LLM_FINISH_REASON] == "stop"
    # Cached prompt tokens are reported apart from the input count.
    assert span.attributes[AIAttributes.LLM_TOKENS_INPUT] == 60
    assert span.attributes[AIAttributes.LLM_TOKENS_OUTPUT] == 5
    assert span.attributes[AIAttributes.LLM_TOKENS_TOTAL] == 105
    assert span.attributes[AIAttributes.LLM_TOKENS_CACHE_READ] == 40
    assert _events(span, AIEvents.PROMPT) == [
        {AIAttributes.PROMPT_ROLE: "system", AIAttributes.PROMPT_CONTENT: "Be brief."},
        {AIAttributes.PROMPT_ROLE: "user", AIAttributes.PROMPT_CONTENT: "Say hello"},
    ]
    assert _events(span, AIEvents.COMPLETION) == [{AIAttributes.COMPLETION_CONTENT: "Hello there"}]


def test_tool_calls_stand_in_for_missing_content(spans):
    client = _client(lambda request: httpx.Response(200, json=TOOL_CALL_COMPLETION))

    client.chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)

    span = _only(spans)
    assert _events(span, AIEvents.COMPLETION) == [
        {AIAttributes.COMPLETION_CONTENT: "[Tool calls: get_weather]"}
    ]
    assert span.attributes[AIAttributes.LLM_FINISH_REASON] == "tool_calls"


REFUSAL = "I cannot assist with that request."


def _refusal_completion(content) -> dict:
    return {
        **COMPLETION,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content, "refusal": REFUSAL},
                "finish_reason": "stop",
            }
        ],
    }


REFUSAL_STREAM = (
    _chunk({"role": "assistant", "refusal": "I cannot "})
    + _chunk({"refusal": "assist with that request."})
    + _chunk(finish_reason="stop")
    + "data: [DONE]\n\n"
)


def _refusal_response(request: httpx.Request) -> httpx.Response:
    if json.loads(request.content).get("stream"):
        return httpx.Response(
            200, content=REFUSAL_STREAM.encode(), headers={"content-type": "text/event-stream"}
        )
    return httpx.Response(200, json=_refusal_completion(None))


@pytest.mark.parametrize("content", [None, ""])
def test_refusal_is_recorded_when_content_is_empty(spans, content):
    client = _client(lambda request: httpx.Response(200, json=_refusal_completion(content)))

    result = client.chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)

    assert result.choices[0].message.refusal == REFUSAL
    assert _events(_only(spans), AIEvents.COMPLETION) == [
        {AIAttributes.COMPLETION_CONTENT: REFUSAL}
    ]


def test_streamed_refusal_is_recorded(spans):
    stream = _client(_refusal_response).chat.completions.create(
        model="gpt-4o-mini", messages=MESSAGES, stream=True
    )
    text = "".join(chunk.choices[0].delta.refusal or "" for chunk in stream if chunk.choices)

    assert text == REFUSAL
    assert _events(_only(spans), AIEvents.COMPLETION) == [
        {AIAttributes.COMPLETION_CONTENT: REFUSAL}
    ]


def test_completion_text_wins_over_a_refusal(spans):
    client = _client(lambda request: httpx.Response(200, json=_refusal_completion("Hello there")))

    client.chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)

    assert _events(_only(spans), AIEvents.COMPLETION) == [
        {AIAttributes.COMPLETION_CONTENT: "Hello there"}
    ]


def test_async_refusal_is_recorded_on_both_paths(spans):
    async def run() -> str:
        client = openai.AsyncOpenAI(
            api_key="test",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(_refusal_response)),
            max_retries=0,
        )
        completion = await client.chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)
        stream = await client.chat.completions.create(
            model="gpt-4o-mini", messages=MESSAGES, stream=True
        )
        streamed = "".join([c.choices[0].delta.refusal or "" async for c in stream if c.choices])
        return f"{completion.choices[0].message.refusal}|{streamed}"

    assert asyncio.run(run()) == f"{REFUSAL}|{REFUSAL}"
    completed, streamed = spans.get_finished_spans()
    assert _events(completed, AIEvents.COMPLETION) == [{AIAttributes.COMPLETION_CONTENT: REFUSAL}]
    assert _events(streamed, AIEvents.COMPLETION) == [{AIAttributes.COMPLETION_CONTENT: REFUSAL}]


def test_stream_is_traced_once_read(spans):
    stream = _client().chat.completions.create(
        model="gpt-4o-mini",
        messages=MESSAGES,
        stream=True,
        stream_options={"include_usage": True},
    )
    assert spans.get_finished_spans() == ()

    text = "".join(chunk.choices[0].delta.content or "" for chunk in stream if chunk.choices)

    assert text == "Hello"
    assert isinstance(stream, openai.Stream)
    span = _only(spans)
    assert span.status.status_code == StatusCode.OK
    assert _events(span, AIEvents.COMPLETION) == [{AIAttributes.COMPLETION_CONTENT: "Hello"}]
    assert span.attributes[AIAttributes.LLM_FINISH_REASON] == "stop"
    assert span.attributes[AIAttributes.LLM_TOKENS_INPUT] == 7
    assert span.attributes[AIAttributes.LLM_TOKENS_OUTPUT] == 2
    assert span.attributes[AIAttributes.LLM_TOKENS_TOTAL] == 9


def test_stream_closed_early_still_ends_the_span(spans):
    with _client().chat.completions.create(
        model="gpt-4o-mini", messages=MESSAGES, stream=True
    ) as stream:
        next(stream)

    span = _only(spans)
    assert _events(span, AIEvents.COMPLETION) == [{AIAttributes.COMPLETION_CONTENT: "Hel"}]


def test_async_completion_and_stream_are_traced(spans):
    async def run() -> str:
        client = _async_client()
        await client.chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)
        stream = await client.chat.completions.create(
            model="gpt-4o-mini", messages=MESSAGES, stream=True
        )
        return "".join([c.choices[0].delta.content or "" async for c in stream if c.choices])

    assert asyncio.run(run()) == "Hello"

    completed, streamed = spans.get_finished_spans()
    assert _events(completed, AIEvents.COMPLETION) == [
        {AIAttributes.COMPLETION_CONTENT: "Hello there"}
    ]
    assert completed.attributes[AIAttributes.LLM_TOKENS_TOTAL] == 105
    assert _events(streamed, AIEvents.COMPLETION) == [{AIAttributes.COMPLETION_CONTENT: "Hello"}]
    assert streamed.status.status_code == StatusCode.OK


def test_error_is_recorded_and_raised(spans):
    client = _client(lambda request: httpx.Response(500, json={"error": {"message": "boom"}}))

    with pytest.raises(openai.InternalServerError):
        client.chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)

    span = _only(spans)
    assert span.status.status_code == StatusCode.ERROR
    assert [event.name for event in span.events if event.name == "exception"]
    assert _events(span, AIEvents.COMPLETION) == []


def test_content_capture_opt_out(spans, monkeypatch):
    monkeypatch.setenv(DISABLE_CONTENT_CAPTURE_ENV, "true")

    _client().chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)

    span = _only(spans)
    assert span.events == ()
    assert span.attributes[AIAttributes.LLM_TOKENS_TOTAL] == 105


def test_raw_response_is_not_traced(spans):
    _client().chat.completions.with_raw_response.create(model="gpt-4o-mini", messages=MESSAGES)

    assert spans.get_finished_spans() == ()


def test_skipped_under_observe_llm(spans):
    set_llm_observation_active(True)
    try:
        _client().chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)
    finally:
        set_llm_observation_active(False)

    assert spans.get_finished_spans() == ()


def test_skipped_inside_a_framework_model_span(spans):
    """Pydantic AI and Agent Framework call the client inside their own chat span."""
    tracer = TracerProvider().get_tracer("framework")

    with tracer.start_as_current_span("chat gpt-4o-mini") as framework_span:
        framework_span.set_attribute("gen_ai.operation.name", "chat")
        _client().chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)

    assert spans.get_finished_spans() == ()


def test_calls_from_langchain_are_left_to_its_integration(spans):
    """LangChain asks for a raw response, except when streaming, where it calls create()."""
    llm = _langchain_model()

    async def run() -> str:
        assert (await llm.ainvoke("Say hello")).content == "Hello there"
        return "".join([chunk.content async for chunk in llm.astream("Say hello")])

    assert llm.invoke("Say hello").content == "Hello there"
    assert "".join(chunk.content for chunk in llm.stream("Say hello")) == "Hello"
    assert asyncio.run(run()) == "Hello"

    assert spans.get_finished_spans() == ()


@pytest.mark.parametrize(
    "caller, traced", [("langchain_openai.chat_models.base", 0), ("my_app.chat", 2)]
)
def test_an_async_stream_belongs_to_the_module_that_opened_it(spans, monkeypatch, caller, traced):
    """langchain-openai 1.8.7 and newer open plain and structured output streams like this."""
    # The caller is named by the globals of its frame, which here are this module's.
    monkeypatch.setitem(globals(), "__name__", caller)

    async def run() -> None:
        completions = _async_client().chat.completions
        request = {"model": "gpt-4o-mini", "messages": MESSAGES}

        plain = await asyncio.wait_for(completions.create(**request, stream=True), timeout=5)
        assert [chunk async for chunk in plain]

        async with AsyncExitStack() as stack:
            opening = stack.enter_async_context(completions.stream(**request))
            structured = await asyncio.wait_for(opening, timeout=5)
            assert [event async for event in structured]

    asyncio.run(run())

    assert len(spans.get_finished_spans()) == traced


JSON_STREAM = (
    _chunk({"role": "assistant", "content": '{"greeting": '})
    + _chunk({"content": '"Hello"}'})
    + _chunk(finish_reason="stop")
    + "data: [DONE]\n\n"
)

GREETING_SCHEMA = {
    "title": "Greeting",
    "type": "object",
    "properties": {"greeting": {"type": "string"}},
    "required": ["greeting"],
}


def _respond_json(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200, content=JSON_STREAM.encode(), headers={"content-type": "text/event-stream"}
    )


def test_structured_output_streams_from_langchain_are_left_to_its_integration(spans):
    """With a response format, LangChain streams through the SDK's ``stream()`` helper."""
    llm = _langchain_model(_respond_json).with_structured_output(
        GREETING_SCHEMA, method="json_schema"
    )

    async def run() -> list:
        return [chunk async for chunk in llm.astream("Say hello")]

    assert list(llm.stream("Say hello"))[-1] == {"greeting": "Hello"}
    assert asyncio.run(run())[-1] == {"greeting": "Hello"}

    assert spans.get_finished_spans() == ()


def test_stream_helper_is_traced(spans):
    with _client().chat.completions.stream(model="gpt-4o-mini", messages=MESSAGES) as stream:
        for _ in stream:
            pass

    span = _only(spans)
    assert _events(span, AIEvents.COMPLETION) == [{AIAttributes.COMPLETION_CONTENT: "Hello"}]


def test_parse_is_traced(spans):
    _client().chat.completions.parse(model="gpt-4o-mini", messages=MESSAGES)

    assert _only(spans).attributes[AIAttributes.LLM_TOKENS_TOTAL] == 105


def test_one_shot_messages_still_reach_the_api(spans):
    sent = []

    def capture(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json=COMPLETION)

    _client(capture).chat.completions.create(model="gpt-4o-mini", messages=iter(MESSAGES))

    assert sent == [MESSAGES]
    assert len(_events(_only(spans), AIEvents.PROMPT)) == 2


def test_multimodal_content_keeps_text_and_drops_image_data(spans):
    content = [
        {"type": "text", "text": "What is this?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]

    _client().chat.completions.create(
        model="gpt-4o-mini", messages=[{"role": "user", "content": content}]
    )

    (prompt,) = _events(_only(spans), AIEvents.PROMPT)
    assert prompt[AIAttributes.PROMPT_CONTENT] == "What is this? [image_url]"


@pytest.mark.parametrize(
    "client, model, expected",
    [
        (SimpleNamespace(base_url="https://api.openai.com/v1/"), "my-finetune", "openai"),
        (
            openai.AzureOpenAI(api_key="k", api_version="v", azure_endpoint="https://x"),
            "d",
            "azure",
        ),
        (SimpleNamespace(base_url="http://localhost:11434/v1/"), "llama3.2", "meta"),
        (SimpleNamespace(base_url="http://localhost:8000/v1/"), "my-model", None),
    ],
)
def test_provider_detection(client, model, expected):
    assert _provider(SimpleNamespace(_client=client), model) == expected


def test_disable_restores_the_client():
    classes, names = (Completions, AsyncCompletions), ("create", "parse")
    originals = [getattr(cls, name) for cls in classes for name in names]
    integration = OpenAIIntegration()

    assert integration.enable()
    patched = [getattr(cls, name) for cls in classes for name in names]
    assert all(new is not old for new, old in zip(patched, originals, strict=True))

    integration.disable()
    assert [getattr(cls, name) for cls in classes for name in names] == originals
    assert integration.enabled is False


def test_registered_for_auto_instrument():
    assert get_all_integrations()["openai"] is get_integration()
    assert get_integration().framework_name == "openai"
