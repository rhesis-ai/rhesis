"""Lets agents on event loops of their own be called side by side, each with its own connections.

Sync code runs its async parts on event loops of its own: ``run_sync`` of an agent framework on
the loop of its thread, ``asyncio.run`` on a new one. They often share one async HTTP client, for
example through a model object made at import, but a connection only works on the loop that opened
it. So while Rhesis calls a function, a client keeps separate connections for each such loop, as
Google's client does by itself. On the app's loop and outside of a call, nothing changes.
"""

import asyncio
import copy
import functools
import importlib
from contextvars import ContextVar
from typing import Any
from weakref import WeakKeyDictionary

#: The app's loop, in a function that Rhesis calls.
app_loop: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar("rhesis_app_loop", default=None)

# What httpx and httpx2 keep their connections in: OpenAI, Anthropic, Gemini, Mistral and others.
_LIBRARIES = ("httpcore", "httpcore2")
# Kept on the loop: its connections hold the loop, so anywhere else they would keep it alive.
_COPIES = "_rhesis_connections"


@functools.cache
def separate_loops() -> None:
    for name in _LIBRARIES:
        try:
            pool = importlib.import_module(name).AsyncConnectionPool
        except (ImportError, AttributeError):
            continue
        pool.handle_async_request = _on_own_pool(pool.handle_async_request)
        pool.aclose = _closing_own_pool(pool.aclose)


def _on_own_pool(handle: Any) -> Any:
    @functools.wraps(handle)
    async def wrapper(self: Any, request: Any) -> Any:
        return await handle(_own_pool(self), request)

    return wrapper


def _closing_own_pool(aclose: Any) -> Any:
    @functools.wraps(aclose)
    async def wrapper(self: Any) -> None:
        own = getattr(asyncio._get_running_loop(), _COPIES, {}).pop(self, None)
        if own is not None:
            await aclose(own)
        await aclose(self)

    return wrapper


def _own_pool(pool: Any) -> Any:
    loop, app = asyncio._get_running_loop(), app_loop.get()
    if app is None or loop is None or loop is app or not hasattr(pool, "_connections"):
        return pool
    copies = getattr(loop, _COPIES, None)
    if copies is None:
        copies = WeakKeyDictionary()
        setattr(loop, _COPIES, copies)
    if pool not in copies:
        copies[pool] = own = copy.copy(pool)
        own._connections, own._requests = [], []
    return copies[pool]
