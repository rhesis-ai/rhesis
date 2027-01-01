"""Lets agents that use a framework's ``run_sync`` be called side by side.

``run_sync`` runs the agent on the event loop of its thread. The async client inside the agent
belongs to the loop that used it first, so calls on several threads fail with "bound to a different
event loop". While Rhesis calls an agent, ``run_sync`` runs it on the app's loop instead, where
async code uses the same agent. Everywhere else ``run_sync`` stays as it is.
"""

import asyncio
import functools
import inspect
import sys
from collections.abc import Callable, Coroutine
from concurrent.futures import CancelledError as WorkCancelled
from concurrent.futures import TimeoutError as StillRunning
from contextvars import ContextVar
from typing import Any

#: The app's loop while Rhesis calls an agent. Frameworks copy the context to their tool threads,
#: so an agent that a tool runs finds it too.
agent_loop: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar(
    "rhesis_agent_loop", default=None
)

# The module and class whose `run_sync` takes the same arguments as its async `run`.
_FRAMEWORKS = (("pydantic_ai", "Agent"), ("agents.run", "AgentRunner"))
_SHARED = "_rhesis_shares_loop"


def share_loop() -> None:
    """Prepare the frameworks that the agent's code has imported by now."""
    for module, name in _FRAMEWORKS:
        cls = getattr(sys.modules.get(module), name, None)
        owner = next((c for c in getattr(cls, "__mro__", ()) if "run_sync" in vars(c)), None)
        if owner is None or not hasattr(owner, "run"):
            continue
        run_sync = vars(owner)["run_sync"]
        if inspect.isfunction(run_sync) and not hasattr(run_sync, _SHARED):
            owner.run_sync = _on_agent_loop(run_sync)


def _on_agent_loop(run_sync: Callable) -> Callable:
    @functools.wraps(run_sync)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        loop = agent_loop.get()
        # On a running loop `run_sync` raises its own, clear error.
        if loop is None or loop.is_closed() or asyncio._get_running_loop() is not None:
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
        try:
            return await work, None
        except SystemExit as exc:  # raised here, it would end the app's loop
            return None, exc

    future = asyncio.run_coroutine_threadsafe(outcome(), loop)
    while True:
        try:
            result, exited = future.result(timeout=1)
            break
        except StillRunning:
            if future.done():
                raise  # the agent's own TimeoutError
            if loop.is_closed():
                raise asyncio.CancelledError from None
        except WorkCancelled:
            # As `run_sync` raises it itself. This one is no Exception, so a retry lets it pass.
            raise asyncio.CancelledError from None
    if exited is not None:
        raise exited
    return result
