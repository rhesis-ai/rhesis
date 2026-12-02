"""At most a few target previews per user at once, per process.

A preview reads recent traces and matches them in Python, and the route is sync, so it
keeps running after the browser cancels it. An editor that fires several in a burst would
otherwise hold that many threadpool slots and database connections, and starve the
user's other requests. A request past the limit waits briefly for a slot, then gets 429.
"""

import threading
from collections import defaultdict
from contextlib import contextmanager
from typing import Dict, Iterator

#: Previews one user may run at once in one process.
MAX_PREVIEWS_PER_USER = 2
#: How long a request waits for a free slot before it is refused.
SLOT_WAIT_SECONDS = 5.0


class PreviewBusy(Exception):
    """Every preview slot of this user stayed taken for ``SLOT_WAIT_SECONDS``."""


_lock = threading.Lock()
_slots: Dict[str, threading.BoundedSemaphore] = defaultdict(
    lambda: threading.BoundedSemaphore(MAX_PREVIEWS_PER_USER)
)


@contextmanager
def preview_slot(user_id: str) -> Iterator[None]:
    with _lock:
        slot = _slots[user_id]
    if not slot.acquire(timeout=SLOT_WAIT_SECONDS):
        raise PreviewBusy()
    try:
        yield
    finally:
        slot.release()
