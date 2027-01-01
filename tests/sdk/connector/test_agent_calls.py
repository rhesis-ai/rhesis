"""Agent code that brings its own ideas about event loops, threads and exits."""

import asyncio
import contextvars
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import BaseModel

from rhesis.sdk.connector.executor import TestExecutor as Executor
from tests.sdk.connector.conftest import Framework


async def _run(func, count=1):
    """The outputs, or the error of the first call that failed."""
    executor = Executor()
    results = await asyncio.gather(
        *[executor.execute(func, "agent", {"message": i}) for i in range(count)]
    )
    errors = [r["error"] for r in results if r["error"]]
    return errors[0] if errors else [r["output"] for r in results]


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
        f"from {__name__} import {agent.__name__} as agent, _run\n"
        "print(asyncio.run(_run(agent, 3)))"
    )
    assert _python(code) == "[0, 1, 2]"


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


@pytest.mark.asyncio
async def test_a_score_that_is_not_a_plain_number_stays_a_number():
    numpy = pytest.importorskip("numpy")

    def metric(input, output):
        return {"score": numpy.float32(0.5), "details": {"n": numpy.int64(3), "d": Decimal("0.5")}}

    inputs = {"input": "a", "output": "b"}
    result = await Executor().execute_metric(metric, "metric", inputs, list(inputs))
    assert (result["score"], result["details"]) == (0.5, {"n": 3, "d": 0.5})
