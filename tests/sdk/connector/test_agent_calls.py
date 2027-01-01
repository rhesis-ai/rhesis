"""Agent code that brings its own ideas about event loops, threads and exits."""

import asyncio
import contextvars
import inspect
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

import pytest
from pydantic import BaseModel

from rhesis.sdk.connector import agent_calls, run_sync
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

    count = agent_calls._pool(asyncio.get_running_loop())._max_workers * 2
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


async def _blocks_on_a_thread(message):
    """Async code that holds up the loop while a thread runs another agent."""

    async def reply(message):
        return message

    with ThreadPoolExecutor(1) as pool:
        context = contextvars.copy_context()
        return pool.submit(context.run, Framework(reply).run_sync, message).result()


def _returns_it(message):
    return _blocks_on_a_thread(message)


def _runs_it(message):
    return Framework(_blocks_on_a_thread).run_sync(message)


@pytest.mark.parametrize("agent", [_blocks_on_a_thread, _returns_it, _runs_it])
def test_a_loop_that_waits_for_a_thread_is_not_waited_for(agent):
    """In a process of its own: if this hangs, nothing inside it can stop it."""
    code = (
        "import asyncio\n"
        "from rhesis.sdk.connector import run_sync\n"
        f"from {__name__} import {agent.__name__} as agent, _run\n"
        "run_sync._FRAMEWORKS['tests.sdk.connector.conftest'] = 'Framework'\n"
        "print(asyncio.run(_run(agent, 3)))"
    )
    assert _python(code) == "[0, 1, 2]"


def test_a_loop_that_stops_without_being_closed_lets_the_process_end():
    code = (
        "import asyncio\n"
        "from rhesis.sdk.connector import agent_calls, run_sync\n"
        "from tests.sdk.connector.conftest import Framework\n"
        "run_sync._FRAMEWORKS['tests.sdk.connector.conftest'] = 'Framework'\n"
        "loop = asyncio.new_event_loop()\n"
        "agent = Framework(asyncio.sleep)\n"
        "call = agent_calls.call(lambda: agent.run_sync(60))\n"
        "task = loop.create_task(call)\n"
        "loop.run_until_complete(asyncio.sleep(0.2))\n"
        "print('stopped')"
    )
    assert _python(code) == "stopped"


def _python(code):
    root = Path(__file__).parents[3]
    path = os.pathsep.join([str(root), *filter(None, sys.path)])
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": path},
        capture_output=True,
        text=True,
        timeout=15,
    )
    return done.stdout.strip()


@pytest.mark.asyncio
async def test_a_reply_that_comes_as_the_wait_runs_out_is_not_lost(monkeypatch):
    def late(futures, timeout):
        waited = wait(futures, timeout=0)
        wait(futures)
        return waited

    monkeypatch.setattr(run_sync, "wait", late)
    agent = Framework(lambda message: asyncio.sleep(0.01, message))
    assert await _run(lambda message: agent.run_sync(message), 5) == list(range(5))


@pytest.mark.asyncio
async def test_a_framework_imported_by_the_function_is_prepared_too(monkeypatch, tmp_path):
    (tmp_path / "late_framework.py").write_text(
        "from tests.sdk.connector.conftest import Framework\n\n\nclass Agent(Framework):\n"
        "    run = Framework.run\n    run_sync = Framework.run_sync.__wrapped__\n"
    )
    monkeypatch.syspath_prepend(tmp_path)
    monkeypatch.setitem(run_sync._FRAMEWORKS, "late_framework", "Agent")
    run_sync.share_loop()
    client = LoopBoundClient()

    def agent(message):
        from late_framework import Agent

        return Agent(client.ask).run_sync(message)

    try:
        assert await _run(agent, 10) == list(range(10))
    finally:
        sys.modules.pop("late_framework", None)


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


@pytest.mark.asyncio
async def test_a_result_with_a_date_reaches_the_platform():
    class Reply(BaseModel):
        output: str
        at: datetime

    def agent(message):
        return Reply(output="hi", at=datetime(2026, 1, 2))

    assert await _run(agent) == [{"output": "hi", "at": "2026-01-02T00:00:00"}]


@pytest.mark.asyncio
async def test_a_result_that_json_cannot_hold_is_an_error_not_silence():
    assert "keys must be str" in await _run(lambda message: {("a", "b"): 1})


@pytest.mark.asyncio
async def test_a_metric_with_a_date_in_its_details_reaches_the_platform():
    def metric(input, output):
        return {"score": 1.0, "details": {"at": datetime(2026, 1, 2)}}

    inputs = {"input": "a", "output": "b"}
    result = await Executor().execute_metric(metric, "metric", inputs, list(inputs))
    assert result["details"] == {"at": "2026-01-02T00:00:00"}


def test_importing_a_framework_from_a_zip_leaves_its_loader_alone(tmp_path):
    """All modules in a zip share one loader."""
    with ZipFile(tmp_path / "app.zip", "w") as app:
        app.writestr("zipped_framework.py", "import zipped_helper\n\n\nclass Agent: ...\n")
        app.writestr("zipped_helper.py", "")
        app.writestr("zipped_later.py", "")
    code = (
        "import sys\n"
        "from rhesis.sdk.connector import run_sync\n"
        f"sys.path.insert(0, {str(tmp_path / 'app.zip')!r})\n"
        "run_sync._FRAMEWORKS['zipped_framework'] = 'Agent'\n"
        "run_sync.share_loop()\n"
        "import zipped_framework, zipped_later\n"
        "print(type(zipped_framework.__loader__).__name__)"
    )
    assert _python(code) == "zipimporter"


@pytest.mark.asyncio
async def test_a_larger_thread_pool_of_the_app_counts(monkeypatch):
    monkeypatch.setattr(agent_calls, "_threads", None)
    loop = asyncio.get_running_loop()
    usual = agent_calls._pool(loop)._max_workers
    loop.set_default_executor(ThreadPoolExecutor(usual + 20))
    together = threading.Barrier(usual + 20, timeout=5)

    def agent(message):
        together.wait()
        return message

    assert await _run(agent, usual + 20) == list(range(usual + 20))
