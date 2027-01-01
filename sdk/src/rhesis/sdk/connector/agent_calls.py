"""Calls agent code however it is written: sync code on threads, async code on the app's loop."""

import asyncio
import contextvars
import inspect
import os
from collections.abc import Awaitable, Callable, Iterable
from concurrent.futures import CancelledError as WorkCancelled
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any

from rhesis.sdk.connector.run_sync import agent_loop, share_loop
from rhesis.telemetry.context import get_root_trace_id, set_root_trace_id

_threads: ThreadPoolExecutor | None = None


def _pool(loop: asyncio.AbstractEventLoop) -> ThreadPoolExecutor:
    """As large as the loop's default pool, but not that one: with `run_sync` these threads wait
    for work on the loop, which may need a thread too (a DNS lookup, say) and never get one."""
    global _threads
    size = min(32, (os.cpu_count() or 1) + 4)  # Python's own default
    size = max(size, getattr(getattr(loop, "_default_executor", None), "_max_workers", 0))
    if _threads is None or _threads._max_workers < size:
        _threads = ThreadPoolExecutor(size, thread_name_prefix="rhesis-agent")
    return _threads


async def call(func: Callable, *args: Any, **kwargs: Any) -> Any:
    """*func*'s result: awaited, or read to its end, when it isn't finished yet."""
    if inspect.iscoroutinefunction(func):
        result = await _finish(func(*args, **kwargs))
    else:
        share_loop()
        result = await _call_sync(func, args, kwargs)
    return await _call_sync(_join, (result,), {}) if inspect.isgenerator(result) else result


async def _call_sync(func: Callable, args: tuple, kwargs: dict) -> Any:
    """On a thread, so a long call (an LLM, say) doesn't block the WebSocket's pings. The thread
    gets a copy of the context, so contextvars such as the test execution context reach the
    function and the tracer."""
    loop = asyncio.get_running_loop()
    context = contextvars.copy_context()
    context.run(agent_loop.set, loop)
    result, trace_id = await loop.run_in_executor(
        _pool(loop), partial(context.run, _on_thread, func, args, kwargs)
    )
    # A wrapped async function, or an object with an async __call__, looks sync until now. What
    # it set in the context belongs to the rest of its work.
    if inspect.isawaitable(result) or inspect.isasyncgen(result):
        context.run(agent_loop.set, None)
        result = await loop.create_task(_finish(result), context=context)
        trace_id = context.run(get_root_trace_id)
    if trace_id:
        set_root_trace_id(trace_id)
    return result


def _on_thread(func: Callable, args: tuple, kwargs: dict) -> tuple[Any, str | None]:
    try:
        result = func(*args, **kwargs)
        if inspect.isgenerator(result):
            result = _join(result)
        return result, get_root_trace_id()
    except SystemExit as exc:
        raise _exited(exc) from exc
    except (asyncio.CancelledError, WorkCancelled) as exc:
        raise _cancelled() from exc


async def _finish(work: Awaitable | Any) -> Any:
    try:
        result = await work if inspect.isawaitable(work) else work
        if inspect.isasyncgen(result):
            return "".join([str(chunk) async for chunk in result])
        return result
    except SystemExit as exc:
        raise _exited(exc) from exc
    except asyncio.CancelledError as exc:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise  # the connector is stopping
        raise _cancelled() from exc


def _join(stream: Iterable) -> str:
    return "".join(str(chunk) for chunk in stream)


def _exited(exc: SystemExit) -> RuntimeError:
    return RuntimeError(f"The agent's code called sys.exit({exc.code!r}).")


def _cancelled() -> RuntimeError:
    return RuntimeError("The agent's code was cancelled from within.")
