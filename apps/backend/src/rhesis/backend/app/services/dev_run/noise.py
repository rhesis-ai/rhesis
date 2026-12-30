"""The statistics behind ``compare_runs`` (contract 10.2 to 10.7): an exact paired sign-flip
test per metric, Holm's correction across metrics, and what could settle a close call.
Pure functions over per-test differences; nothing here reads the database."""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from rhesis.backend.app.constants import ComparisonVerdict

ALPHA = 0.05
#: Fewer matched tests than this can never reach ALPHA: with 5, the smallest p is 2/32.
MIN_TESTS = 6
#: Up to this many tests every sign pattern is counted; above it, a seeded sample.
EXACT_MAX_TESTS = 16
SAMPLED_PATTERNS = 20_000
#: Below this difference in pass rate a close call is not worth more runs.
SETTLE_MIN_DELTA = 0.02
# Float sums of the same values in another order differ in the last bits.
_TOLERANCE = 1e-9


@dataclass(frozen=True)
class SignFlip:
    p: float
    """Share of sign patterns whose mean is at least as far from 0 as the observed one."""
    noise: float
    """Half-width of the band a change that did nothing stays inside 95% of the time:
    the result is outside the noise exactly when ``|delta| > noise``."""
    exact: bool


def _pattern_sums(diffs: Sequence[float]) -> List[float]:
    sums = [0.0]
    for d in diffs:
        sums = [s + d for s in sums] + [s - d for s in sums]
    return sums


def _sampled_sums(diffs: Sequence[float], seed: str) -> List[float]:
    rng = random.Random(int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], "big"))
    return [sum(d if rng.random() < 0.5 else -d for d in diffs) for _ in range(SAMPLED_PATTERNS)]


def sign_flip(diffs: Sequence[float], seed: str = "") -> SignFlip:
    """The two-sided paired sign-flip test of ``mean(diffs) == 0``.

    Exact over all ``2^k`` patterns up to ``EXACT_MAX_TESTS`` tests, else from a sample
    seeded by ``seed``, so the same comparison always gives the same answer.
    """
    k = len(diffs)
    if k == 0:
        return SignFlip(p=1.0, noise=0.0, exact=True)
    exact = k <= EXACT_MAX_TESTS
    sums = _pattern_sums(diffs) if exact else _sampled_sums(diffs, seed)
    means = sorted((abs(s) / k for s in sums), reverse=True)
    observed = abs(sum(diffs)) / k
    p = sum(1 for m in means if m >= observed - _TOLERANCE) / len(means)
    # At most ALPHA of patterns may lie beyond the band: it ends at the first mean past them.
    allowed = math.floor(ALPHA * len(means) + _TOLERANCE)
    noise = means[min(allowed, len(means) - 1)]
    return SignFlip(p=p, noise=noise, exact=exact)


def holm(p_values: Mapping[str, float]) -> Dict[str, float]:
    """Holm's step-down adjusted p-values: the smallest times m, the next times m - 1, and
    so on, never below the one before and never above 1."""
    ordered = sorted(p_values.items(), key=lambda item: (item[1], item[0]))
    m = len(ordered)
    adjusted: Dict[str, float] = {}
    running = 0.0
    for rank, (key, p) in enumerate(ordered):
        running = max(running, min(1.0, (m - rank) * p))
        adjusted[key] = running
    return adjusted


def metric_verdict(k: int, delta: float, p: float) -> ComparisonVerdict:
    if k < MIN_TESTS:
        return ComparisonVerdict.TOO_FEW_TESTS
    if p <= ALPHA and delta > 0:
        return ComparisonVerdict.BETTER
    if p <= ALPHA and delta < 0:
        return ComparisonVerdict.WORSE
    return ComparisonVerdict.NOT_DISTINGUISHABLE


def tests_for(metrics: int) -> int:
    """The fewest tests that, all moving the same way, give one of ``metrics`` metrics a
    verdict after Holm's correction."""
    n = MIN_TESTS
    while metrics * 2 / 2**n > ALPHA:
        n += 1
    return n


@dataclass(frozen=True)
class MetricOutcome:
    key: str
    k: int
    delta: float
    p: float


def overall_verdict(outcomes: Sequence[MetricOutcome]) -> ComparisonVerdict:
    """``worse`` when any metric is worse after Holm's correction, ``better`` when at least one
    is better and none worse, ``too_few_tests`` when no metric has enough tests."""
    testable = [o for o in outcomes if o.k >= MIN_TESTS]
    if not testable:
        return ComparisonVerdict.TOO_FEW_TESTS
    adjusted = holm({o.key: o.p for o in testable})
    if any(adjusted[o.key] <= ALPHA and o.delta < 0 for o in testable):
        return ComparisonVerdict.WORSE
    if any(adjusted[o.key] <= ALPHA and o.delta > 0 for o in testable):
        return ComparisonVerdict.BETTER
    return ComparisonVerdict.NOT_DISTINGUISHABLE


@dataclass(frozen=True)
class Settle:
    #: Fewer than MIN_TESTS tests moved with the change: the tests to add until enough do.
    tests_changed: Optional[int] = None
    tests_needed: Optional[int] = None
    #: Indices of tests that moved against the change.
    against: Tuple[int, ...] = ()


def settle(before: Sequence[float], after: Sequence[float], delta: float) -> Optional[Settle]:
    """What could still settle a close call (contract 10.7). None when the difference is too
    small to chase or there is nothing to plan from.

    Repeats only sharpen each test's pass rate; the sign-flip p is set by which way each test
    moved. With ``n`` tests moving with the change the smallest p is ``2 / 2^n``, reached
    only when none moved against it. So a close call has either fewer than MIN_TESTS tests
    moving with the change (add tests) or a test that moved against it (check that test:
    more repeats help only if its move was noise).
    """
    if len(before) < 2 or abs(delta) < SETTLE_MIN_DELTA:
        return None
    direction = 1 if delta > 0 else -1
    diffs = [(a - b) * direction for a, b in zip(after, before, strict=True)]
    toward = sum(1 for d in diffs if d > _TOLERANCE)
    if toward < MIN_TESTS:
        return Settle(tests_changed=toward, tests_needed=MIN_TESTS)
    against = tuple(i for i, d in enumerate(diffs) if d < -_TOLERANCE)
    return Settle(against=against) if against else None
