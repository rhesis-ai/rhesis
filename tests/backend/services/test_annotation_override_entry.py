"""A reviewer's verdict on a stored metric entry, and taking it back."""

import pytest

from rhesis.backend.app.outcomes import Execution, Verdict, classify_metrics
from rhesis.backend.app.services.annotation_override.entry import (
    automated_entry,
    override_entry,
    revert_entry,
)
from rhesis.backend.app.services.metric_results import effective_verdict, override_state

SKIPPED = {"is_successful": None, "score": None, "not_applicable": True, "reason": "No context."}
CRASHED = {"is_successful": None, "error": "timed out"}
PASSED = {"is_successful": True, "score": 1.0}


@pytest.mark.parametrize("passed", [True, False])
def test_a_verdict_on_a_metric_that_was_not_applicable_counts(passed):
    entry = dict(SKIPPED)
    override_entry(entry, passed, "a-1", "user")

    verdict = Verdict.PASS if passed else Verdict.FAIL
    assert classify_metrics({"m": entry}) == (Execution.OK, verdict)
    assert effective_verdict(entry) is passed
    assert override_state(entry) == (None, True)


@pytest.mark.parametrize("judged", [SKIPPED, CRASHED, PASSED])
def test_taking_the_verdict_back_gives_what_the_judge_left(judged):
    entry = dict(judged)
    override_entry(entry, False, "a-1", "user")
    override_entry(entry, True, "a-2", "user")
    assert automated_entry(entry) == judged

    revert_entry(entry)
    assert entry == judged


def test_agreeing_with_the_judge_leaves_no_override():
    entry = dict(PASSED)
    override_entry(entry, True, "a-1", "user")
    assert entry == PASSED
