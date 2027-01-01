"""Agent code that brings its own ideas about event loops, threads and exits."""

import asyncio
import contextvars
import inspect
import threading
import time

import pytest

from rhesis.sdk.connector import agent_calls
from rhesis.sdk.connector.executor import TestExecutor as Executor
from tests.sdk.connector.conftest import Framework

pytestmark = pytest.mark.usefixtures("framework")


class LoopBoundClient:
    """Like an async HTTP client: it belongs to the loop that used it first."""

    loop = None

    async def ask(self, message):
        loop = asyncio.get_running_loop()
        self.loop = self.loop or loop
        if self.loop is not loop:
            raise RuntimeError("bound to a different event loop")
        await asyncio.sleep(0.005)
        return message


async def _run(func, count=1):
    """The outputs, or the error of the first call that failed."""
    executor = Executor()
    results = await asyncio.gather(
        *[executor.execute(func, "agent", {"message": i}) for i in range(count)]
    )
    errors = [r["error"] for r in results if r["error"]]
    return errors[0] if errors else [r["output"] for r in results]


@pytest.mark.asyncio
async def test_sync_and_async_code_can_share_an_agent():
    client = LoopBoundClient()

    def sync(message):
        return Framework(client.ask).run_sync(message)

    both = await asyncio.gather(_run(sync, 10), _run(client.ask, 10))
    assert both == [list(range(10)), list(range(10))]
    assert await client.ask("the app's own user") == "the app's own user"


@pytest.mark.asyncio
async def test_sync_calls_run_side_by_side():
    together = threading.Barrier(3, timeout=5)

    async def wait(_):
        await asyncio.to_thread(together.wait)

    def plain(message):
        together.wait()

    def runs_a_loop(message):
        Framework(wait).run_sync(message)

    assert await _run(plain, 3) == [None] * 3
    assert await _run(runs_a_loop, 3) == [None] * 3


@pytest.mark.asyncio
async def test_more_calls_than_threads_do_not_lock_up():
    """Work on the loop can need a thread itself, for a DNS lookup for example."""

    async def work(message):
        return await asyncio.to_thread(lambda: message)

    def agent(message):
        return Framework(work).run_sync(message)

    count = agent_calls._THREADS._max_workers * 2
    assert await asyncio.wait_for(_run(agent, count), 20) == list(range(count))


@pytest.mark.asyncio
async def test_other_code_finds_its_thread_as_it_always_was():
    """No event loop of ours: code that makes its own keeps a real one."""

    def agent(message):
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        loop.set_exception_handler(None)

        async def main():
            return await loop.run_in_executor(None, lambda: message)

        return loop.run_until_complete(main())

    assert await asyncio.wait_for(_run(agent, 5), 5) == list(range(5))


@pytest.mark.asyncio
async def test_run_sync_outside_of_a_call_stays_on_its_own_loop():
    async def where(_):
        return asyncio.get_running_loop()

    app_loop = asyncio.get_running_loop()
    agent = Framework(where)
    assert await _run(lambda message: agent.run_sync("") is app_loop) == [True]
    assert await asyncio.to_thread(agent.run_sync, "") is not app_loop


@pytest.mark.asyncio
async def test_an_agent_that_a_tool_runs_shares_the_loop_too():
    client = LoopBoundClient()

    def tool(message):
        return Framework(client.ask).run_sync(message)

    async def agent(message):
        await client.ask(message)
        return await asyncio.to_thread(tool, message)

    assert await _run(agent, 10) == list(range(10))


def _pydantic_agent(reply):
    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    async def model(messages, info):
        return ModelResponse(parts=[TextPart(await reply("hi"))])

    agent = Agent(FunctionModel(model))
    return agent, lambda message: agent.run_sync("hi").output


def _openai_agent(reply):
    from agents.run import AgentRunner

    class Runner(AgentRunner):
        async def run(self, starting_agent, input, **kwargs):
            return await reply(input)

    runner = Runner()
    return runner, lambda message: runner.run_sync(None, "hi")


@pytest.mark.parametrize("make", [_pydantic_agent, _openai_agent])
@pytest.mark.asyncio
async def test_real_frameworks_share_the_loop(make, monkeypatch):
    monkeypatch.undo()
    client = LoopBoundClient()
    agent, call = make(client.ask)
    assert await _run(call, 10) == ["hi"] * 10
    assert client.loop is asyncio.get_running_loop()
    if make is _pydantic_agent:
        assert agent.name == "agent"  # still named after the caller's variable


def test_run_and_run_sync_take_the_same_arguments():
    from agents.run import AgentRunner
    from pydantic_ai import Agent

    for cls in (Agent, AgentRunner):
        of = [
            list(inspect.signature(getattr(cls, name)).parameters) for name in ("run", "run_sync")
        ]
        assert of[0] == of[1]


@pytest.mark.asyncio
async def test_the_context_reaches_the_agent():
    current = contextvars.ContextVar("current", default="unset")
    current.set("this test")

    async def read(_):
        return current.get()

    def agent(message):
        return Framework(read).run_sync(message)

    assert await _run(agent) == ["this test"]


@pytest.mark.parametrize("style", ["sync", "run_sync", "async"])
@pytest.mark.asyncio
async def test_an_agent_that_exits_fails_its_own_call_only(style):
    async def leave(_=None):
        raise SystemExit(3)

    def sync(message):
        raise SystemExit(3)

    def run_sync(message):
        Framework(leave).run_sync(message)

    async def awaits(message):
        await leave()

    agent = {"sync": sync, "run_sync": run_sync, "async": awaits}[style]
    assert await _run(agent) == "The agent's code called sys.exit(3)."
    assert await _run(lambda message: message) == [0]


@pytest.mark.parametrize("style", ["sync", "run_sync", "async"])
@pytest.mark.asyncio
async def test_an_agent_that_cancels_itself_reports_it(style):
    async def cancels(message):
        raise asyncio.CancelledError

    def sync(message):
        raise asyncio.CancelledError

    agent = {"sync": sync, "run_sync": Framework(cancels).run_sync, "async": cancels}[style]
    assert await _run(agent) == "The agent's code was cancelled from within."


@pytest.mark.asyncio
async def test_a_timeout_in_the_agent_is_its_own():
    async def too_slow(message):
        raise TimeoutError("model too slow")

    assert await _run(lambda message: Framework(too_slow).run_sync(message)) == "model too slow"


@pytest.mark.asyncio
async def test_what_a_wrapper_sets_reaches_the_coroutine_it_returns():
    tenant = contextvars.ContextVar("tenant", default="none")

    async def work():
        return tenant.get()

    def agent(message):
        tenant.set("acme")
        return work()

    assert await _run(agent) == ["acme"]


@pytest.mark.parametrize("style", ["sync", "async"])
@pytest.mark.asyncio
async def test_stopping_the_connector_cancels_a_call(style):
    async def awaits(message):
        await asyncio.sleep(5)

    agent = {"sync": lambda message: time.sleep(0.2), "async": awaits}[style]
    call = asyncio.create_task(_run(agent))
    await asyncio.sleep(0.05)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
