"""Wakes a running job the moment it is cancelled.

Cancelling calls Celery's ``revoke()``, which reaches every worker at once. For a task that
is already running Celery only adds its id to a set, and sends no signal. ``revoke`` is
registered here again, to do what Celery does and then wake the job that waits for it.
"""

import asyncio
import threading
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional

from celery.utils.functional import maybe_list
from celery.worker import control

from rhesis.backend.jobs.execution.shared import is_task_revoked

# The consumer thread reads it, and the threads that run jobs change it. A list, because the
# broker may deliver a task again while its first run is still going.
_waiting: Dict[str, List[Callable[[], None]]] = {}
_lock = threading.Lock()


@control.control_command(name="revoke", variadic="task_id", signature="[id1 [id2 [... [idN]]]]")
def revoke(state: Any, task_id: Any, terminate: bool = False, signal: Any = None, **kwargs: Any):
    """Revoke task by task id (or list of ids)."""
    reply = control.revoke(state, task_id, terminate, signal, **kwargs)
    with _lock:
        for revoked_id in maybe_list(task_id) or []:
            for wake in _waiting.get(revoked_id, []):
                wake()
    return reply


@contextmanager
def revoked_event(task_id: Optional[str]) -> Iterator[asyncio.Event]:
    """An event on the running loop that is set once *task_id* is revoked, or already is."""
    event = asyncio.Event()
    if not task_id:
        yield event
        return
    loop = asyncio.get_running_loop()

    def wake() -> None:
        loop.call_soon_threadsafe(event.set)

    with _lock:
        _waiting.setdefault(task_id, []).append(wake)
    try:
        # After registering, so a revoke arriving in between isn't missed.
        if is_task_revoked(task_id):
            event.set()
        yield event
    finally:
        # Before the loop closes, which would make the wake-up fail.
        with _lock:
            _waiting[task_id].remove(wake)
            if not _waiting[task_id]:
                del _waiting[task_id]
