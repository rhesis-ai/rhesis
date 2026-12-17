"""Which test of which run the current call belongs to, for agent code that tags its writes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from rhesis.telemetry.constants import TestExecutionContext as TestContextConstants
from rhesis.telemetry.context import get_test_execution_context

_FIELDS = TestContextConstants.Fields


@dataclass(frozen=True)
class CurrentTest:
    test_run_id: str
    test_id: str
    repeat_index: int

    @property
    def tag(self) -> str:
        """Unique per test and repeat in a run; write it with test data so a probe finds it
        (``ProbeContext.tag`` is the same string)."""
        return f"{self.test_run_id}:{self.test_id}:{self.repeat_index}"


def current_test() -> Optional[CurrentTest]:
    """The Rhesis test this call runs for, or None outside a test run."""
    context = get_test_execution_context()
    if not context:
        return None
    run_id, test_id = context.get(_FIELDS.TEST_RUN_ID), context.get(_FIELDS.TEST_ID)
    if not run_id or not test_id:
        return None
    return CurrentTest(
        test_run_id=str(run_id),
        test_id=str(test_id),
        repeat_index=int(context.get(_FIELDS.REPEAT_INDEX) or 0),
    )
