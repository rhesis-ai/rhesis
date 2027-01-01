"""Runs the WebSocket on a thread of its own, and what it receives on the app's event loop.

An agent that holds up the app's loop, with a blocking call for example, would otherwise hold up
the answers to the platform's pings too, and the platform closes a connection that stays silent.
"""

import asyncio
import contextlib
import contextvars
import logging
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from typing import Any

logger = logging.getLogger(__name__)

Work = Callable[..., Coroutine[Any, Any, None]]


class NetworkThread:
    """Made on the app's loop. The thread ends with `run`, with that loop, or with the process."""

    # How often the thread checks that the app's loop is still there.
    APP_CHECK_SECONDS = 1.0

    def __init__(self) -> None:
        self._app = asyncio.get_running_loop()
        # Agents see the context variables that were set when the connector started.
        self._context = contextvars.copy_context()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stopping = asyncio.Event()
        self._ended = False
        # An event loop only holds a weak reference to its tasks.
        self._handlers: set[asyncio.Task] = set()

    async def run(self, work: Work, close: Work) -> None:
        """Do *work* on the thread. When this is cancelled, as by an app that stops, the thread
        runs *close* and ends by itself, also if nobody waits for that."""
        self._loop = asyncio.new_event_loop()
        done: Future[None] = Future()
        threading.Thread(
            target=self._serve, args=(work, close, done), name="rhesis-connector", daemon=True
        ).start()
        finished = asyncio.wrap_future(done)
        try:
            await asyncio.shield(finished)
        except asyncio.CancelledError:
            self._end_handlers()
            with contextlib.suppress(RuntimeError):  # it has just ended
                self._loop.call_soon_threadsafe(self._stopping.set)
            await asyncio.shield(finished)
            raise
        self._end_handlers()

    async def call(self, work: Coroutine[Any, Any, Any]) -> Any:
        """The result of *work*, done on the thread."""
        if self._loop is None or self._loop.is_closed():
            work.close()
            raise RuntimeError("WebSocket not connected")
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(work, self._loop))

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

    def _serve(self, work: Work, close: Work, done: Future) -> None:
        try:
            with asyncio.Runner(loop_factory=lambda: self._loop) as runner:
                runner.run(self._work_until_stopped(work, close))
        except Exception as e:
            logger.error(f"The connector's thread ended: {e}")
        finally:
            done.set_result(None)

    async def _work_until_stopped(self, work: Work, close: Work) -> None:
        working = asyncio.create_task(work())
        stopping = asyncio.create_task(self._stopping.wait())
        while not (working.done() or stopping.done() or self._app.is_closed()):
            await asyncio.wait(
                {working, stopping},
                timeout=self.APP_CHECK_SECONDS,
                return_when=asyncio.FIRST_COMPLETED,
            )
        if not working.done():
            await close()
            working.cancel()
        stopping.cancel()
        await asyncio.gather(working, stopping, return_exceptions=True)
