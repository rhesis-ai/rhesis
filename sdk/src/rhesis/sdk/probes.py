"""What a probe receives: which test of which run it reads state for, and when."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

#: A probe's state is a JSON object of at most this size, as UTF-8 JSON.
MAX_STATE_BYTES = 256 * 1024


class ProbePhase(str, Enum):
    BEFORE = "before"
    AFTER = "after"


@dataclass(frozen=True)
class ProbeContext:
    test_run_id: str
    test_id: str
    repeat_index: int
    phase: ProbePhase

    @property
    def tag(self) -> str:
        """The test's tag, as ``current_test().tag`` gave it to the agent's writes."""
        return f"{self.test_run_id}:{self.test_id}:{self.repeat_index}"
