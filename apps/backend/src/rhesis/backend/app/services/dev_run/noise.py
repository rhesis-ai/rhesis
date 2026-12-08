"""The statistics behind ``compare_runs`` (contract 10.2 to 10.7): an exact paired sign-flip
test per metric, Holm's correction across metrics, and how many repeats would settle a close
call. Pure functions over per-test differences; nothing here reads the database."""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence

from rhesis.backend.app.constants import ComparisonVerdict

ALPHA = 0.05
#: Fewer matched tests than this can never reach ALPHA: with 5, the smallest p is 2/32.
MIN_TESTS = 6
#: Up to this many tests every sign pattern is counted; above it, a seeded sample.
EXACT_MAX_TESTS = 16
SAMPLED_PATTERNS = 20_000
#: Below this difference in pass rate a close call is not worth more runs.
SETTLE_MIN_DELTA = 0.02
MAX_REPEATS = 10
# Float sums of the same values in another order differ in the last bits.
_TOLERANCE = 1e-9
# t(0.975, df) for df 1 to 30; 1.96 beyond. Used for planning only.
_T_975 = (
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
)  # fmt: skip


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


def t_975(df: int) -> float:
    return _T_975[df - 1] if 1 <= df <= len(_T_975) else 1.96


def _within(rates: Sequence[float], repeats: int) -> float:
    """Mean within-test variance of a pass rate measured over ``repeats`` plays."""
    if not rates:
        return 0.0
    if repeats <= 1:
        return 0.25
    return sum(p * (1 - p) / (repeats - 1) for p in rates) / len(rates)


def _variance(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return sum((v - mean) ** 2 for v in values) / (len(values) - 1)


@dataclass(frozen=True)
class Settle:
    repeats_needed: Optional[int] = None
    tests_needed: Optional[int] = None
    #: Set when fewer than MIN_TESTS tests moved: no number of repeats can reach ALPHA then.
    tests_changed: Optional[int] = None


def settle(
    before: Sequence[float],
    after: Sequence[float],
    repeats_before: int,
    repeats_after: int,
    delta: float,
) -> Optional[Settle]:
    """More repeats of the new run (or more tests) that would likely settle a close call,
    by a normal approximation (contract 10.7). None when the difference is too small to
    chase or there is nothing to plan from."""
    k = len(before)
    if k < 2 or abs(delta) < SETTLE_MIN_DELTA:
        return None
    diffs = [a - b for a, b in zip(after, before, strict=True)]
    moved = sum(1 for d in diffs if abs(d) > _TOLERANCE)
    if moved < MIN_TESTS:
        return Settle(tests_needed=MIN_TESTS, tests_changed=moved)
    w_before = _within(before, repeats_before)
    w_after = _within(after, repeats_after)
    between = max(_variance(diffs) - w_before - w_after, 0.0)
    t = t_975(k - 1)

    def half_width(repeats: float) -> float:
        scaled = w_after * repeats_after / repeats if math.isfinite(repeats) else 0.0
        return t * math.sqrt((between + scaled + w_before) / k)

    for repeats in range(repeats_after + 1, MAX_REPEATS + 1):
        if half_width(repeats) < abs(delta):
            return Settle(repeats_needed=repeats)
    limit = half_width(math.inf)
    return Settle(tests_needed=max(k + 1, math.ceil(k * (limit / abs(delta)) ** 2)))
