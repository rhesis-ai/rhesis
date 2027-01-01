"""Lets agents that use a framework's ``run_sync`` be called side by side.

``run_sync`` runs the agent on the event loop of its thread. The async client inside the agent
belongs to the loop that used it first, so calls on several threads fail with "bound to a different
event loop". While Rhesis calls a sync function, its ``run_sync`` runs the agent on the app's loop
instead, where async code uses the same agent. Everywhere else ``run_sync`` stays as it is.
"""

import asyncio
import functools
import inspect
import sys
from collections.abc import Callable, Coroutine
from concurrent.futures import wait
from contextvars import ContextVar
from importlib.abc import MetaPathFinder
from types import ModuleType
from typing import Any

#: The app's loop, in a sync function that Rhesis calls. Never set for code that runs on the loop:
#: if that blocks on a thread, and the thread waits for the loop, both wait forever.
agent_loop: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar(
    "rhesis_agent_loop", default=None
)

# The modules and their class whose `run_sync` takes the same arguments as its async `run`.
_FRAMEWORKS = {"pydantic_ai": "Agent", "agents.run": "AgentRunner"}
_SHARED = "_rhesis_shares_loop"


def share_loop() -> None:
    """Prepare the frameworks, also one that the agent's function imports only when it runs."""
    for name in _FRAMEWORKS:
        if name in sys.modules:
            _prepare(sys.modules[name])
    if _when_imported not in sys.meta_path:
        sys.meta_path.insert(0, _when_imported)


class _WhenImported(MetaPathFinder):
    """Prepares a framework as part of its import, so that no call gets it unprepared."""

    def find_spec(self, fullname: str, path: Any, target: Any = None) -> Any:
        if fullname not in _FRAMEWORKS:
            return None
        others = (f for f in sys.meta_path if f is not self and hasattr(f, "find_spec"))
        spec = next(filter(None, (f.find_spec(fullname, path, target) for f in others)), None)
        if spec is not None and hasattr(spec.loader, "exec_module"):
            spec.loader = _Loader(spec.loader)
        return spec


class _Loader:
    """The framework's own loader, which other modules may share, and then `_prepare`."""

    def __init__(self, loader: Any):
        self._loader = loader

    def create_module(self, spec: Any) -> Any:
        return self._loader.create_module(spec)

    def exec_module(self, module: Any) -> None:
        module.__loader__ = module.__spec__.loader = self._loader
        self._loader.exec_module(module)
        _prepare(module)


_when_imported = _WhenImported()


def _prepare(module: ModuleType) -> None:
    cls = getattr(module, _FRAMEWORKS[module.__name__], None)
    owner = next((c for c in getattr(cls, "__mro__", ()) if "run_sync" in vars(c)), None)
    if owner is None or not hasattr(owner, "run"):
        return
    run_sync = vars(owner)["run_sync"]
    if inspect.isfunction(run_sync) and not hasattr(run_sync, _SHARED):
        owner.run_sync = _on_agent_loop(run_sync)


def _on_agent_loop(run_sync: Callable) -> Callable:
    @functools.wraps(run_sync)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        loop = agent_loop.get()
        # On a running loop `run_sync` raises its own, clear error.
        if loop is None or not loop.is_running() or asyncio._get_running_loop() is not None:
            return run_sync(self, *args, **kwargs)
        _name_agent(self, kwargs)
        return _wait(self.run(*args, **kwargs), loop)

    setattr(wrapper, _SHARED, True)
    return wrapper


def _name_agent(agent: Any, kwargs: dict) -> None:
    """Pydantic AI names an agent after the caller's variable. Seen from the loop, there is none."""
    infer = getattr(agent, "_infer_name", None)
    if infer is not None and kwargs.get("infer_name", True) and agent.name is None:
        frame = inspect.currentframe()
        infer(frame.f_back if frame else None)


def _wait(work: Coroutine, loop: asyncio.AbstractEventLoop) -> Any:
    async def outcome() -> tuple[Any, SystemExit | None]:
        agent_loop.set(None)
        try:
            return await work, None
        except SystemExit as exc:  # raised here, it would end the app's loop
            return None, exc

    future = asyncio.run_coroutine_threadsafe(outcome(), loop)
    while not wait([future], timeout=1).done:
        if not loop.is_running():
            future.cancel()
            break
    if future.cancelled():
        # As `run_sync` raises it itself. This one is no Exception, so a retry lets it pass.
        raise asyncio.CancelledError
    result, exited = future.result()
    if exited is not None:
        raise exited
    return result
