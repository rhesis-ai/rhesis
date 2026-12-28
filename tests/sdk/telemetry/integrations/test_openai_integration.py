"""Tests for the OpenAI SDK integration.

These drive real ``openai`` clients over a mocked HTTP transport, so the patched methods
see the same completion, response, stream and error objects they would in production, and
assert on the spans that come out.
"""

import asyncio
import json
import sys
from contextlib import AsyncExitStack, nullcontext
from types import SimpleNamespace

import httpx
import openai
import pytest
from openai.resources.chat.completions import AsyncCompletions, Completions
from openai.resources.responses import AsyncResponses, Responses
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from rhesis.telemetry.attributes import MAX_CONTENT_LENGTH, AIAttributes, AIEvents
from rhesis.telemetry.context import set_llm_observation_active

from rhesis.sdk.telemetry.integrations import get_all_integrations
from rhesis.sdk.telemetry.integrations.agent_framework import MAFIntegration
from rhesis.sdk.telemetry.integrations.genai import DISABLE_CONTENT_CAPTURE_ENV
from rhesis.sdk.telemetry.integrations.haystack import HaystackIntegration
from rhesis.sdk.telemetry.integrations.langchain import LangChainIntegration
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


# The Responses API: another request, another reply, and streams made of typed events.
RESPONSE_REQUEST = {"model": "gpt-5-mini", "input": "Say hello"}

MESSAGE = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "status": "completed",
    "content": [{"type": "output_text", "text": "Hello there", "annotations": []}],
}

RESPONSE = {
    "id": "resp_1",
    "object": "response",
    "created_at": 1,
    "model": "gpt-5-mini-2025-08-07",
    "status": "completed",
    "output": [
        {
            "id": "rs_1",
            "type": "reasoning",
            "summary": [],
            # OpenAI keeps this to itself; servers for open-weight models send it.
            "content": [{"type": "reasoning_text", "text": "They want a greeting."}],
        },
        MESSAGE,
    ],
    "parallel_tool_calls": True,
    "tool_choice": "auto",
    "tools": [],
    "usage": {
        "input_tokens": 100,
        "input_tokens_details": {"cached_tokens": 40},
        "output_tokens": 25,
        "output_tokens_details": {"reasoning_tokens": 20},
        "total_tokens": 125,
    },
}


def _event(kind: str, **fields) -> dict:
    return {"type": kind, "item_id": "msg_1", "output_index": 0, "content_index": 0, **fields}


RESPONSE_EVENTS = [
    _event("response.created", response={**RESPONSE, "status": "in_progress", "output": []}),
    _event("response.output_item.added", item={**MESSAGE, "content": []}),
    _event("response.content_part.added", part={**MESSAGE["content"][0], "text": ""}),
    _event("response.output_text.delta", delta="Hello", logprobs=[]),
    _event("response.output_text.delta", delta=" there", logprobs=[]),
    _event("response.completed", response=RESPONSE),
]


def _answer(reply: dict, events: list[dict]):
    """A handler for the Responses API: ``reply``, or ``events`` when asked to stream."""
    stream = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)

    def respond(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content).get("stream"):
            return httpx.Response(
                200, content=stream.encode(), headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(200, json=reply)

    return respond


def _respond(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/responses"):
        return _answer(RESPONSE, RESPONSE_EVENTS)(request)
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


def _langchain_model(handler=_respond, **options):
    transport = httpx.MockTransport(handler)
    return pytest.importorskip("langchain_openai").ChatOpenAI(
        model="gpt-4o-mini",
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(transport=transport),
        http_async_client=httpx.AsyncClient(transport=transport),
        **options,
    )


@pytest.fixture
def spans(monkeypatch):
    """Enable the integration against a private provider; yield the span exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    # The global provider can only be set once per process, and other tests own it.
    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)

    integration = OpenAIIntegration()
    assert integration.enable()
    yield exporter
    integration.disable()


def _only(exporter: InMemorySpanExporter):
    (span,) = exporter.get_finished_spans()
    return span


def _events(span, name: str) -> list[dict]:
    return [dict(event.attributes) for event in span.events if event.name == name]


def _completion(span) -> str:
    (event,) = _events(span, AIEvents.COMPLETION)
    return event[AIAttributes.COMPLETION_CONTENT]


def _chat(client: openai.OpenAI):
    return client.chat.completions.create(model="gpt-4o-mini", messages=MESSAGES)


def _response(client: openai.OpenAI):
    return client.responses.create(**RESPONSE_REQUEST)


both_apis = pytest.mark.parametrize("call", [_chat, _response])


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


@both_apis
def test_error_is_recorded_and_raised(spans, call):
    client = _client(lambda request: httpx.Response(500, json={"error": {"message": "boom"}}))

    with pytest.raises(openai.InternalServerError):
        call(client)

    span = _only(spans)
    assert span.status.status_code == StatusCode.ERROR
    assert [event.name for event in span.events if event.name == "exception"]
    assert _events(span, AIEvents.COMPLETION) == []


@both_apis
def test_content_capture_opt_out(spans, monkeypatch, call):
    monkeypatch.setenv(DISABLE_CONTENT_CAPTURE_ENV, "true")

    result = call(_client())

    span = _only(spans)
    assert span.events == ()
    assert span.attributes[AIAttributes.LLM_TOKENS_TOTAL] == result.usage.total_tokens


def test_raw_response_is_not_traced(spans):
    _client().chat.completions.with_raw_response.create(model="gpt-4o-mini", messages=MESSAGES)

    assert spans.get_finished_spans() == ()


@both_apis
def test_skipped_under_observe_llm(spans, call):
    set_llm_observation_active(True)
    try:
        call(_client())
    finally:
        set_llm_observation_active(False)

    assert spans.get_finished_spans() == ()


@both_apis
def test_skipped_inside_a_framework_model_span(spans, call):
    """Pydantic AI and Agent Framework call the client inside their own chat span."""
    tracer = TracerProvider().get_tracer("framework")

    with tracer.start_as_current_span("chat gpt-4o-mini") as framework_span:
        framework_span.set_attribute("gen_ai.operation.name", "chat")
        call(_client())

    assert spans.get_finished_spans() == ()
    assert dict(framework_span.attributes) == {"gen_ai.operation.name": "chat"}


@pytest.mark.parametrize(
    "options, streamed", [({}, "Hello"), ({"use_responses_api": True}, "Hello there")]
)
def test_calls_from_langchain_are_left_to_its_integration(spans, options, streamed):
    """LangChain asks for a raw response, except when streaming, where it calls create()."""
    llm = _langchain_model(**options)

    async def run() -> str:
        assert (await llm.ainvoke("Say hello")).text == "Hello there"
        return "".join([chunk.text async for chunk in llm.astream("Say hello")])

    assert llm.invoke("Say hello").text == "Hello there"
    assert "".join(chunk.text for chunk in llm.stream("Say hello")) == streamed
    assert asyncio.run(run()) == streamed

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


def test_response_is_traced(spans):
    result = _client().responses.create(**RESPONSE_REQUEST, instructions="Be brief.")

    assert result.output_text == "Hello there"
    span = _only(spans)
    assert span.name == "ai.llm.invoke"
    assert span.status.status_code == StatusCode.OK
    assert span.attributes[AIAttributes.OPERATION_TYPE] == AIAttributes.OPERATION_LLM_INVOKE
    assert span.attributes[AIAttributes.MODEL_NAME] == "gpt-5-mini"
    assert span.attributes[AIAttributes.MODEL_PROVIDER] == "openai"
    assert span.attributes[AIAttributes.LLM_FINISH_REASON] == "completed"
    assert span.attributes[AIAttributes.LLM_TOKENS_INPUT] == 60
    assert span.attributes[AIAttributes.LLM_TOKENS_OUTPUT] == 25
    assert span.attributes[AIAttributes.LLM_TOKENS_TOTAL] == 125
    assert span.attributes[AIAttributes.LLM_TOKENS_CACHE_READ] == 40
    assert _events(span, AIEvents.PROMPT) == [
        {AIAttributes.PROMPT_ROLE: "system", AIAttributes.PROMPT_CONTENT: "Be brief."},
        {AIAttributes.PROMPT_ROLE: "user", AIAttributes.PROMPT_CONTENT: "Say hello"},
    ]
    # The answer without the reasoning.
    assert _completion(span) == "Hello there"


def test_every_way_to_get_a_response_is_traced(spans):
    responses = _client().responses
    responses.parse(**RESPONSE_REQUEST)
    assert list(responses.create(**RESPONSE_REQUEST, stream=True))
    with responses.stream(**RESPONSE_REQUEST) as stream:
        assert stream.get_final_response().output_text == "Hello there"

    async def run() -> None:
        responses = _async_client().responses
        await responses.create(**RESPONSE_REQUEST)
        await responses.parse(**RESPONSE_REQUEST)
        assert [event async for event in await responses.create(**RESPONSE_REQUEST, stream=True)]
        async with responses.stream(**RESPONSE_REQUEST) as stream:
            assert (await stream.get_final_response()).output_text == "Hello there"

    asyncio.run(run())

    finished = spans.get_finished_spans()
    assert [_completion(span) for span in finished] == ["Hello there"] * 7
    assert [span.attributes[AIAttributes.LLM_TOKENS_TOTAL] for span in finished] == [125] * 7
    assert {span.status.status_code for span in finished} == {StatusCode.OK}


def test_response_stream_ends_its_span_with_the_last_event(spans):
    """Many callers stop at that event, and leave the stream itself open."""
    stream = _client().responses.create(**RESPONSE_REQUEST, stream=True)
    assert spans.get_finished_spans() == ()

    assert next(event for event in stream if event.type == "response.completed")

    assert isinstance(stream, openai.Stream)
    span = _only(spans)
    assert _completion(span) == "Hello there"
    assert span.attributes[AIAttributes.LLM_TOKENS_TOTAL] == 125


def test_response_stream_closed_early_keeps_what_arrived(spans):
    with _client().responses.create(**RESPONSE_REQUEST, stream=True) as stream:
        assert next(event for event in stream if event.type == "response.output_text.delta")

    span = _only(spans)
    assert _completion(span) == "Hello"
    assert AIAttributes.LLM_TOKENS_TOTAL not in span.attributes


def test_long_texts_are_cut_to_the_limit(spans):
    """A stream fills the limit with its parts, and then repeats the whole reply."""
    text = "x" * (MAX_CONTENT_LENGTH + 1)
    reply = {
        **RESPONSE,
        "output": [{**MESSAGE, "content": [{**MESSAGE["content"][0], "text": text}]}],
    }
    events = [
        _event("response.output_text.delta", delta=text),
        _event("response.completed", response=reply),
    ]
    client = _client(_answer(reply, events))

    assert list(client.responses.create(model="gpt-5-mini", input=text, stream=True))

    span = _only(spans)
    (prompt,) = _events(span, AIEvents.PROMPT)
    assert prompt[AIAttributes.PROMPT_CONTENT] == text[:MAX_CONTENT_LENGTH]
    assert _completion(span) == text[:MAX_CONTENT_LENGTH]


FUNCTION_CALL = {
    "id": "fc_1",
    "type": "function_call",
    "call_id": "call_1",
    "name": "get_weather",
    "arguments": "{}",
}

WEB_SEARCH = {
    "id": "ws_1",
    "type": "web_search_call",
    "status": "completed",
    "action": {"type": "search", "query": "weather"},
}


@pytest.mark.parametrize(
    "output, events, expected",
    [
        # OpenAI sends the call alone; a compatible server may add an empty message.
        (
            [{**MESSAGE, "content": None}, FUNCTION_CALL],
            [_event("response.output_item.added", item=FUNCTION_CALL)],
            "[Tool calls: get_weather]",
        ),
        # A built-in tool has a type and no name.
        (
            [WEB_SEARCH],
            [_event("response.output_item.added", item=WEB_SEARCH)],
            "[Tool calls: web_search_call]",
        ),
        (
            [{**MESSAGE, "content": [{"type": "refusal", "refusal": REFUSAL}]}],
            [
                _event("response.refusal.delta", delta="I cannot "),
                _event("response.refusal.delta", delta="assist with that request."),
            ],
            REFUSAL,
        ),
    ],
)
def test_response_without_text_says_what_came_instead(spans, output, events, expected):
    """Also when a stream breaks off before the event that repeats the whole reply."""
    responses = _client(_answer({**RESPONSE, "output": output}, events)).responses

    responses.create(**RESPONSE_REQUEST)
    assert list(responses.create(**RESPONSE_REQUEST, stream=True))

    assert [_completion(span) for span in spans.get_finished_spans()] == [expected] * 2


def test_response_cut_short_says_why(spans):
    reply = {
        **RESPONSE,
        "status": "incomplete",
        "incomplete_details": {"reason": "max_output_tokens"},
    }
    responses = _client(_answer(reply, [_event("response.incomplete", response=reply)])).responses

    responses.create(**RESPONSE_REQUEST)
    assert list(responses.create(**RESPONSE_REQUEST, stream=True))

    finished = spans.get_finished_spans()
    assert len(finished) == 2
    for span in finished:
        assert span.status.status_code == StatusCode.OK
        assert span.attributes[AIAttributes.LLM_FINISH_REASON] == "max_output_tokens"
        assert span.attributes[AIAttributes.LLM_TOKENS_TOTAL] == 125


@pytest.mark.parametrize(
    "error, description",
    [({"code": "server_error", "message": "Overloaded"}, "Overloaded"), (None, "failed")],
)
def test_failed_response_is_an_error_although_nothing_is_raised(spans, error, description):
    reply = {**RESPONSE, "status": "failed", "output": [], "usage": None, "error": error}
    events = [
        _event("response.output_text.delta", delta="Hel"),
        _event("response.failed", response=reply),
    ]
    responses = _client(_answer(reply, events)).responses

    responses.create(**RESPONSE_REQUEST)
    assert list(responses.create(**RESPONSE_REQUEST, stream=True))

    completed, streamed = spans.get_finished_spans()
    for span in (completed, streamed):
        assert span.status.status_code == StatusCode.ERROR
        assert span.status.description == description
    assert _events(completed, AIEvents.COMPLETION) == []
    assert _completion(streamed) == "Hel"


@pytest.mark.parametrize(
    "fields, outcome, description",
    [
        ({"message": "Overloaded"}, nullcontext(), "Overloaded"),
        ({}, nullcontext(), "error"),
        ({"error": {"message": "Overloaded"}}, pytest.raises(openai.APIError), "Overloaded"),
    ],
)
def test_error_event_in_a_response_stream_is_an_error(spans, fields, outcome, description):
    """The SDK hands the event to the caller, or raises if it wraps an ``error``."""
    events = [_event("response.output_text.delta", delta="Hel"), _event("error", **fields)]
    stream = _client(_answer(RESPONSE, events)).responses.create(**RESPONSE_REQUEST, stream=True)

    with outcome:
        assert list(stream)

    span = _only(spans)
    assert span.status.status_code == StatusCode.ERROR
    assert span.status.description == description
    assert _completion(span) == "Hel"


def test_response_input_items_become_prompts(spans):
    """An agent sends the reply back with the next question, and what its tools returned."""
    client = _client()
    reply = client.responses.create(**RESPONSE_REQUEST)
    spans.clear()
    screenshot = {"type": "computer_screenshot", "image_url": "data:image/png;base64,AAAA"}

    client.responses.create(
        model="gpt-5-mini",
        input=[
            *reply.output,
            FUNCTION_CALL,
            {"type": "function_call_output", "call_id": "call_1", "output": "Sunny"},
            {"type": "custom_tool_call_output", "call_id": "call_2", "output": "Warm"},
            {"type": "computer_call_output", "call_id": "call_3", "output": screenshot},
            {"id": "msg_0"},
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "And this?"},
                    {"type": "input_image", "image_url": "data:image/png;base64,AAAA"},
                ],
            },
        ],
    )

    prompts = _events(_only(spans), AIEvents.PROMPT)
    assert [
        (prompt[AIAttributes.PROMPT_ROLE], prompt[AIAttributes.PROMPT_CONTENT])
        for prompt in prompts
    ] == [
        ("assistant", "[reasoning]"),
        ("assistant", "Hello there"),
        ("assistant", "[Tool calls: get_weather]"),
        ("tool", "Sunny"),
        ("tool", "Warm"),
        ("tool", "[computer_call_output]"),
        ("assistant", "[item_reference]"),
        ("user", "And this? [input_image]"),
    ]


def test_model_of_a_stored_prompt_is_read_from_the_response(spans):
    _client().responses.create(prompt={"id": "pmpt_1"})

    assert _only(spans).attributes[AIAttributes.MODEL_NAME] == "gpt-5-mini-2025-08-07"


def test_responses_that_come_back_unread_are_not_traced(spans):
    responses = _client().responses

    responses.with_raw_response.create(**RESPONSE_REQUEST)
    with responses.with_streaming_response.create(**RESPONSE_REQUEST) as response:
        response.parse()
    responses.create(**RESPONSE_REQUEST, background=True)

    assert spans.get_finished_spans() == ()

    # A stream has the answer in it, in the background or not.
    assert list(responses.create(**RESPONSE_REQUEST, background=True, stream=True))
    assert _completion(_only(spans)) == "Hello there"


def _ask_langchain() -> str:
    return _langchain_model(use_responses_api=True).invoke("Say hello").text


def _ask_haystack() -> str:
    haystack = pytest.importorskip("haystack")
    generators = pytest.importorskip("haystack.components.generators.chat")
    generator = generators.OpenAIResponsesChatGenerator(
        api_key=haystack.utils.Secret.from_token("test"),
        http_client_kwargs={"transport": httpx.MockTransport(_respond)},
    )
    pipeline = haystack.Pipeline()
    pipeline.add_component("llm", generator)
    question = haystack.dataclasses.ChatMessage.from_user("Say hello")
    return pipeline.run({"llm": {"messages": [question]}})["llm"]["replies"][0].text


def _ask_agent_framework() -> str:
    agent_framework = pytest.importorskip("agent_framework")
    chat_client = pytest.importorskip("agent_framework.openai").OpenAIChatClient(
        model="gpt-5-mini", async_client=_async_client()
    )

    async def run() -> str:
        return (await agent_framework.Agent(client=chat_client).run("Say hello")).text

    return asyncio.run(run())


@pytest.mark.parametrize(
    "integration, ask",
    [
        (LangChainIntegration, _ask_langchain),
        (HaystackIntegration, _ask_haystack),
        (MAFIntegration, _ask_agent_framework),
    ],
)
def test_frameworks_on_the_responses_api_are_traced_once(spans, monkeypatch, integration, ask):
    """By their own integration, with this one enabled next to it."""
    # Haystack's integration asks the default client, and other tests can leave one behind.
    monkeypatch.setattr("rhesis.sdk.decorators.get_default_client", lambda: None)
    # Agent Framework stays instrumented once its integration has been on, so reset it.
    settings = pytest.importorskip("agent_framework.observability").OBSERVABILITY_SETTINGS
    for name in ("enable_instrumentation", "enable_sensitive_data"):
        monkeypatch.setattr(settings, name, getattr(settings, name))

    framework = integration()
    assert framework.enable()
    try:
        assert ask() == "Hello there"
    finally:
        framework.disable()

    names = [span.name for span in spans.get_finished_spans()]
    assert names.count("ai.llm.invoke") == 1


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
    classes = (Completions, AsyncCompletions, Responses, AsyncResponses)
    names = ("create", "parse")
    originals = [getattr(cls, name) for cls in classes for name in names]
    integration = OpenAIIntegration()

    assert integration.enable()
    patched = [getattr(cls, name) for cls in classes for name in names]
    assert all(new is not old for new, old in zip(patched, originals, strict=True))

    integration.disable()
    assert [getattr(cls, name) for cls in classes for name in names] == originals
    assert integration.enabled is False


def test_older_openai_versions_are_traced_as_far_as_they_go(monkeypatch):
    """``responses`` came with openai 1.66, and ``chat.completions.parse`` with 1.92."""
    monkeypatch.setitem(sys.modules, "openai.resources.responses", None)
    classes = (Completions, AsyncCompletions)
    for cls in classes:
        monkeypatch.delattr(cls, "parse")
    originals = [cls.create for cls in classes]
    integration = OpenAIIntegration()

    assert integration.enable()
    assert all(cls.create is not old for cls, old in zip(classes, originals, strict=True))

    integration.disable()
    assert [cls.create for cls in classes] == originals


def test_registered_for_auto_instrument():
    assert get_all_integrations()["openai"] is get_integration()
    assert get_integration().framework_name == "openai"
