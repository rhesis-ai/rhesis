"""Runs the WebSocket on a thread of its own, and what it receives on the app's event loop.

An agent that holds up the app's loop, with a blocking call for example, would otherwise hold up
the answers to the platform's pings too, and the platform closes a connection that stays silent.
"""

import asyncio
import contextlib
import contextvars
import logging
import threading
import time
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from typing import Any

logger = logging.getLogger(__name__)

Work = Callable[..., Coroutine[Any, Any, None]]


class NetworkThread:
    """Made on the app's loop. The thread ends with `run`, with that loop, or with the process."""

    # How often the thread checks that the app's loop is still there.
    APP_CHECK_SECONDS = 1.0
    # A loop that isn't running can't answer. Blocked is fine: it still counts as running.
    APP_IDLE_SECONDS = 30.0

    def __init__(self) -> None:
        self._app = asyncio.get_running_loop()
        # Agents see the context variables that were set when the connector started.
        self._context = contextvars.copy_context()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stopping = asyncio.Event()
        self._ended = False
        self._done: Future[None] = Future()
        # Calls still waiting for the thread. The lock covers this and the closing of its loop.
        self._calls: set[Future] = set()
        self._lock = threading.Lock()
        # An event loop only holds a weak reference to its tasks.
        self._handlers: set[asyncio.Task] = set()

    async def run(self, work: Work, close: Work) -> None:
        """Do *work* on the thread. When this is cancelled, as by an app that stops, the thread
        runs *close* and ends by itself, also if nobody waits for that."""
        self._loop = asyncio.new_event_loop()
        threading.Thread(
            target=self._serve, args=(work, close), name="rhesis-connector", daemon=True
        ).start()
        try:
            await self._wait()
        except asyncio.CancelledError:
            self._end_handlers()
            await self.end()
            raise
        self._end_handlers()

    async def end(self) -> None:
        """Stop the work, and wait until it has stopped."""
        if self._loop is None:
            return
        with contextlib.suppress(RuntimeError):  # it has just ended
            self._loop.call_soon_threadsafe(self._stopping.set)
        await self._wait()

    async def _wait(self) -> None:
        # Shielded: giving up on the wait must not mark the thread as done.
        await asyncio.shield(asyncio.wrap_future(self._done))

    async def app_running(self) -> None:
        """Return once the app's loop runs."""
        while not self._app.is_running():
            await asyncio.sleep(self.APP_CHECK_SECONDS)

    async def call(self, work: Coroutine[Any, Any, Any]) -> Any:
        """The result of *work*, done on the thread. A ConnectionError if the thread ends first."""
        try:
            with self._lock:
                call = asyncio.run_coroutine_threadsafe(work, self._loop)
                self._calls.add(call)
        except (RuntimeError, AttributeError) as e:  # the loop is closed, or not there yet
            work.close()
            raise ConnectionError("WebSocket not connected") from e
        call.add_done_callback(self._calls.discard)
        try:
            return await asyncio.wrap_future(call)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            raise ConnectionError("WebSocket not connected") from None

    def on_app(self, handler: Work, *args: Any) -> None:
        """Start *handler* on the app's loop, without waiting for it."""
        try:
            self._app.call_soon_threadsafe(self._start, handler, args, context=self._context)
        except RuntimeError:
            logger.debug("The app's event loop is closed")

    def _start(self, handler: Work, args: tuple) -> None:
        if self._ended:
            return
        task = self._app.create_task(handler(*args))
        self._handlers.add(task)
        task.add_done_callback(self._handled)

    def _end_handlers(self) -> None:
        self._ended = True
        for handler in self._handlers:
            handler.cancel()

    def _handled(self, task: asyncio.Task) -> None:
        self._handlers.discard(task)
        if not task.cancelled() and task.exception():
            logger.error(f"Error handling message: {task.exception()}")

    def _serve(self, work: Work, close: Work) -> None:
        try:
            with asyncio.Runner(loop_factory=lambda: self._loop) as runner:
                runner.run(self._work_until_stopped(work, close))
        finally:
            with self._lock:
                unanswered = list(self._calls)
            for call in unanswered:
                call.cancel()

    async def _work_until_stopped(self, work: Work, close: Work) -> None:
        working = asyncio.create_task(work())
        stopping = asyncio.create_task(self._stopping.wait())
        ran_at = time.monotonic()
        try:
            while not (working.done() or stopping.done() or self._app.is_closed()):
                await asyncio.wait(
                    {working, stopping},
                    timeout=self.APP_CHECK_SECONDS,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if self._app.is_running():
                    ran_at = time.monotonic()
                elif time.monotonic() - ran_at > self.APP_IDLE_SECONDS:
                    await close(for_good=False)
            if not working.done():
                await close(for_good=True)
                working.cancel()
            stopping.cancel()
            await asyncio.gather(working, stopping, return_exceptions=True)
            if not working.cancelled() and working.exception():
                logger.error("The connection to Rhesis ended", exc_info=working.exception())
        finally:
            # Before the loop closes, which waits for a slow address lookup.
            self._done.set_result(None)
