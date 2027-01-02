"""The one outcome a test gets from all its trials."""

import pytest

from rhesis.backend.app.outcomes import Outcome, outcome_of_trials

P, F, E = Outcome.PASS, Outcome.FAIL, Outcome.ERROR
N, C, W = Outcome.INCONCLUSIVE, Outcome.CANCELLED, Outcome.PENDING


@pytest.mark.parametrize(
    ("trials", "expected"),
    [
        ([P, P, P], P),
        # One failed trial is enough.
        ([P, F, P], F),
        # Trials without a verdict change nothing.
        ([P, E, E], P),
        ([F, N], F),
        ([E, N], E),
        ([N, C], N),
        ([C, W], C),
        ([W], W),
        ([], W),
    ],
)
def test_outcome_of_trials(trials, expected):
    assert outcome_of_trials(trials) == expected
