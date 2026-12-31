"""Slots shared fairly between organizations.

A freed slot goes to the waiting request whose organization has the fewest running, the oldest
first among equals. So one organization's many requests can't keep another's waiting.
"""

import threading
import time
from collections import Counter


class FairSlots:
    def __init__(self, count: int) -> None:
        self._free = count
        self._running: Counter[str] = Counter()
        self._waiting: list[tuple[str, object]] = []
        self._changed = threading.Condition()

    def acquire(self, owner: str, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        turn = (owner, object())
        with self._changed:
            self._waiting.append(turn)
            try:
                while not (self._free and self._next() is turn):
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return False
                    self._changed.wait(left)
                self._free -= 1
                self._running[owner] += 1
                return True
            finally:
                self._waiting.remove(turn)
                self._changed.notify_all()

    def release(self, owner: str) -> None:
        with self._changed:
            self._free += 1
            self._running[owner] -= 1
            if not self._running[owner]:
                del self._running[owner]
            self._changed.notify_all()

    def _next(self) -> tuple[str, object]:
        # min() keeps the first of equals, and the list is in order of arrival.
        return min(self._waiting, key=lambda turn: self._running[turn[0]])
