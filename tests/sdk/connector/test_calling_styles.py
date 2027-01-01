"""An agent can be written in many ways. Each has to give its reply, one trace with its steps
inside, and must not block the connection, with several tests running side by side."""

import asyncio
import functools
import gc
import time
from datetime import datetime
from unittest.mock import patch

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from rhesis.telemetry.constants import ConversationContext
from rhesis.telemetry.context import get_root_trace_id

from rhesis.sdk.connector.executor import TestExecutor as Executor
from rhesis.sdk.decorators import endpoint
from rhesis.sdk.telemetry.tracer import Tracer, end_conversation
from tests.sdk.connector.conftest import Framework

CALLS = 8
STEP = "ai.step"


_tracer = {}


def _step():
    with _tracer["steps"].start_as_current_span(STEP):
        pass


class LoopBoundClient:
    """Like an async HTTP client: it belongs to the loop that used it first."""

    loop = None

    async def ask(self, message):
        loop = asyncio.get_running_loop()
        self.loop = self.loop or loop
        if self.loop is not loop:
            raise RuntimeError("bound to a different event loop")
        _step()
        await asyncio.sleep(0.01)
        return f"reply {message}"


def _styles():
    client = LoopBoundClient()

    def blocking(message):
        _step()
        time.sleep(0.01)
        return f"reply {message}"

    def run_sync(message):
        return Framework(LoopBoundClient().ask).run_sync(message)

    def asyncio_run(message):
        return asyncio.run(LoopBoundClient().ask(message))

    async def awaits(message):
        return await client.ask(message)

    async def blocks_its_loop(message):
        return blocking(message)

    def returns_a_coroutine(message):
        return client.ask(message)

    def streams(message):
        yield "reply "
        _step()
        yield message

    def streams_with_run_sync(message):
        yield Framework(LoopBoundClient().ask).run_sync(message)

    async def streams_async(message):
        yield "reply "
        await client.ask(message)
        yield message

    def returns_an_async_stream(message):
        return streams_async(message)

    class Agent:
        async def __call__(self, message):
            return await client.ask(message)

    @functools.wraps(awaits)
    def wrapped_async(*args, **kwargs):
        return awaits(*args, **kwargs)

    async def with_settings(settings, message):
        return await client.ask(message)

    return {
        "blocking": blocking,
        "run_sync": run_sync,
        "asyncio_run": asyncio_run,
        "awaits": awaits,
        "blocks_its_loop": blocks_its_loop,
        "returns_a_coroutine": returns_a_coroutine,
        "streams": streams,
        "streams_with_run_sync": streams_with_run_sync,
        "streams_async": streams_async,
        "returns_an_async_stream": returns_an_async_stream,
        "async_object": Agent(),
        "async_method": Agent().__call__,
        "wrapped_async": wrapped_async,
        "partial_of_async": functools.partial(with_settings, {}),
    }


@pytest.fixture
def spans(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = Tracer.__new__(Tracer)
    tracer.tracer = provider.get_tracer("test")
    monkeypatch.setitem(_tracer, "steps", tracer.tracer)
    with patch("rhesis.sdk.decorators._state._default_client") as client:
        client._connector_manager = None
        client.is_disabled = False
        client._tracer = tracer
        yield exporter


@pytest.mark.parametrize("style", list(_styles()))
@pytest.mark.asyncio
async def test_every_style_replies_and_is_traced(spans, style):
    agent = endpoint(name=style)(_styles()[style])
    executor = Executor()

    results = await asyncio.gather(
        *[executor.execute(agent, style, {"message": i}) for i in range(CALLS)]
    )

    assert [(r["error"], r["output"]) for r in results] == [
        (None, f"reply {i}") for i in range(CALLS)
    ]
    finished = spans.get_finished_spans()
    roots = {s.context.span_id: s for s in finished if s.name != STEP}
    steps = [s for s in finished if s.name == STEP]
    traces = {format(s.context.trace_id, "032x") for s in roots.values()}
    assert {r["trace_id"] for r in results} == traces and len(traces) == CALLS
    assert len(steps) == CALLS
    assert all(roots[s.parent.span_id].end_time >= s.end_time for s in steps)


@pytest.mark.parametrize("style", ["coroutine", "stream", "async_stream"])
@pytest.mark.asyncio
async def test_a_bound_resource_stays_open_until_the_reply_is_done(spans, style):
    state = {"open": False}

    def database():
        state["open"] = True
        yield state
        state["open"] = False

    async def reply(db):
        return str(db["open"])

    async def async_stream(db):
        yield str(db["open"])

    def stream(db):
        yield str(db["open"])

    functions = {"coroutine": reply, "stream": stream, "async_stream": async_stream}

    @endpoint(bind={"db": database})
    def agent(message, db):
        return functions[style](db)

    result = await Executor().execute(agent, "agent", {"message": "hi"})
    assert (result["error"], result["output"]) == (None, "True")
    assert state["open"] is False


@pytest.mark.asyncio
async def test_a_failing_coroutine_is_reported_and_traced(spans):
    async def fails():
        raise ValueError("no such order")

    @endpoint()
    def agent(message):
        return fails()

    result = await Executor().execute(agent, "agent", {"message": "hi"})
    assert result["error"] == "no such order"
    (span,) = spans.get_finished_spans()
    assert span.status.status_code is trace.StatusCode.ERROR


@pytest.mark.asyncio
async def test_called_directly_a_wrapped_async_agent_still_returns_a_coroutine(spans):
    agent = endpoint()(_styles()["wrapped_async"])
    assert await agent("hi") == "reply hi"


@pytest.mark.asyncio
async def test_a_call_that_hands_back_a_coroutine_leaves_no_trace_open(spans):
    agent = endpoint()(_styles()["wrapped_async"])
    await asyncio.gather(agent("a"), agent("b"))
    assert get_root_trace_id() is None
    await agent("c")
    roots = [s for s in spans.get_finished_spans() if s.name != STEP]
    assert len({s.context.trace_id for s in roots}) == 3


@pytest.mark.asyncio
async def test_a_step_can_end_the_conversation_of_a_stream(spans):
    def last_step():
        with _tracer["steps"].start_as_current_span(STEP):
            end_conversation()

    @endpoint()
    async def agent(message):
        last_step()
        yield message

    await Executor().execute(agent, "agent", {"message": "bye"})
    ended = ConversationContext.SpanAttributes.CONVERSATION_ENDED
    assert [s.name for s in spans.get_finished_spans() if s.attributes.get(ended)] == [
        "function.agent"
    ]


@pytest.mark.parametrize("given_up", ["unread", "dropped", "closed"])
@pytest.mark.parametrize("style", ["stream", "async_stream"])
@pytest.mark.asyncio
async def test_a_stream_given_up_early_closes_its_resource_last(spans, style, given_up):
    events = []

    def database():
        yield "db"
        events.append("closed")

    async def async_stream():
        try:
            yield 1
            yield 2
        finally:
            events.append("agent done")

    def stream():
        try:
            yield 1
            yield 2
        finally:
            events.append("agent done")

    @endpoint(bind={"db": database})
    def agent(message, db):
        return stream() if style == "stream" else async_stream()

    reply = agent("hi")
    if given_up != "unread":
        next(reply) if style == "stream" else await anext(reply)
    if given_up == "closed":
        reply.close() if style == "stream" else await reply.aclose()
    del reply
    gc.collect()
    await asyncio.sleep(0.01)
    assert events == (["closed"] if given_up == "unread" else ["agent done", "closed"])


@pytest.mark.parametrize("decorate", [endpoint(), endpoint(bind={"db": lambda: iter("x")})])
@pytest.mark.asyncio
async def test_a_stream_gets_what_its_reader_sends_and_throws(spans, decorate):
    @decorate
    def agent(message, db=None):
        return stream()

    async def stream():
        got = yield "first"
        try:
            yield got
        except ValueError:
            yield "rolled back"

    reply = agent("hi")
    assert await anext(reply) == "first"
    assert await reply.asend("sent") == "sent"
    assert await reply.athrow(ValueError()) == "rolled back"


@pytest.mark.asyncio
async def test_calls_made_while_a_stream_is_read_are_traces_of_their_own(spans):
    agent = endpoint()(_styles()["streams_async"])
    other = endpoint()(_styles()["awaits"])
    async for _ in agent("a"):
        assert get_root_trace_id() is None
        await other("b")
        break
    assert get_root_trace_id() is None


def test_an_endpoint_without_a_name_of_its_own_needs_one(spans):
    with pytest.raises(ValueError, match="Give this endpoint a name"):
        endpoint()(functools.partial(print, "small"))


@pytest.mark.parametrize("style", ["sync", "async", "returns_coroutine"])
@pytest.mark.asyncio
async def test_a_result_that_json_cannot_hold_still_reaches_the_caller(spans, style):
    result = {"at": datetime(2026, 1, 1), ("a", "b"): 1}

    async def work(message):
        return result

    functions = {"sync": lambda m: result, "async": work, "returns_coroutine": lambda m: work(m)}
    reply = endpoint(name=style)(functions[style])("hi")
    assert (reply if style == "sync" else await reply) is result


@pytest.mark.parametrize("read_to_the_end", [True, False])
@pytest.mark.asyncio
async def test_a_span_kept_open_while_a_stream_yields_keeps_its_steps(spans, read_to_the_end):
    tracer = _tracer["steps"]

    @endpoint()
    async def agent(message):
        with tracer.start_as_current_span("agent run"):
            try:
                for chunk in "ab":
                    with tracer.start_as_current_span(STEP):
                        pass
                    yield chunk
            finally:
                with tracer.start_as_current_span(STEP):
                    pass

    reply = agent("hi")
    async for _ in reply:
        assert not trace.get_current_span().get_span_context().is_valid
        if not read_to_the_end:
            break
    await reply.aclose()
    done = {s.name: s for s in spans.get_finished_spans()}
    steps = [s for s in spans.get_finished_spans() if s.name == STEP]
    assert len(steps) == (3 if read_to_the_end else 2)
    assert {s.parent.span_id for s in steps} == {done["agent run"].context.span_id}
    assert done["agent run"].parent.span_id == done["function.agent"].context.span_id
