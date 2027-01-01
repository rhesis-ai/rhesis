"""Lets sync agent code be called side by side, each event loop with its own connections.

Sync code runs its async parts on event loops of its own: ``run_sync`` of an agent framework on
the loop of its thread, ``asyncio.run`` on a new one. They often share one async HTTP client, for
example through a model object made at import, but a connection only works on the loop that opened
it. So while Rhesis calls a sync function, a client keeps separate connections for each loop, as
Google's client does by itself. On the app's own loop and outside of a call, nothing changes.
"""

import asyncio
import copy
import functools
import importlib
import threading
from contextvars import ContextVar
from typing import Any
from weakref import WeakKeyDictionary

#: The app's loop, in a sync function that Rhesis calls.
app_loop: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar("rhesis_app_loop", default=None)

# What httpx and httpx2 keep their connections in: OpenAI, Anthropic, Gemini, Mistral and others.
_LIBRARIES = ("httpcore", "httpcore2")
_SEPARATED = "_rhesis_separates_loops"
_pools: WeakKeyDictionary[Any, dict[asyncio.AbstractEventLoop, Any]] = WeakKeyDictionary()
_lock = threading.Lock()


@functools.cache
def separate_loops() -> None:
    for name in _LIBRARIES:
        try:
            pool = importlib.import_module(name).AsyncConnectionPool
        except (ImportError, AttributeError):
            continue
        if not hasattr(pool, _SEPARATED):
            pool.handle_async_request = _on_own_pool(pool.handle_async_request)
            pool.aclose = _closing_own_pool(pool.aclose)
            setattr(pool, _SEPARATED, True)


def _on_own_pool(handle: Any) -> Any:
    @functools.wraps(handle)
    async def wrapper(self: Any, request: Any) -> Any:
        return await handle(_own_pool(self), request)

    return wrapper


def _closing_own_pool(aclose: Any) -> Any:
    @functools.wraps(aclose)
    async def wrapper(self: Any) -> None:
        own = _own_pool(self, create=False)
        if own is not self:
            await aclose(own)
        await aclose(self)

    return wrapper


def _own_pool(pool: Any, create: bool = True) -> Any:
    app, loop = app_loop.get(), asyncio._get_running_loop()
    if app is None or loop is None or loop is app or not hasattr(pool, "_connections"):
        return pool
    with _lock:
        by_loop = _pools.setdefault(pool, {})
        if loop not in by_loop and create:
            for finished in [other for other in by_loop if other.is_closed()]:
                del by_loop[finished]
            by_loop[loop] = own = copy.copy(pool)
            own._connections, own._requests = [], []
        return by_loop.get(loop, pool)
