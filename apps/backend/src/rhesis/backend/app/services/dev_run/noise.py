"""The statistics behind ``compare_runs`` (contract 10.2 to 10.7): an exact paired sign-flip
test per metric (on few tests, an exact test on their repeats), one joint test across
metrics, and what could settle a close call.
Pure functions over per-test differences; nothing here reads the database."""

from __future__ import annotations

import hashlib
import math
import random
from collections import Counter
from dataclasses import dataclass
from itertools import accumulate
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from rhesis.backend.app.constants import ComparisonVerdict

ALPHA = 0.05
#: Fewer matched tests than this can never reach ALPHA: with 5, the smallest p is 2/32.
MIN_TESTS = 6
#: With fewer than MIN_TESTS, repeats can show a clear change once this many tests moved. Not
#: one or two: a reply cached for a whole run repeats itself.
MIN_MOVED_ON_REPEATS = 3
#: Up to this many moved tests every sign pattern is counted; above it, a seeded sample.
EXACT_MAX_TESTS = 16
SAMPLED_PATTERNS = 20_000
#: Below this difference in pass rate a close call is not worth more runs.
SETTLE_MIN_DELTA = 0.02
#: How many repeats of a test passed, of how many.
Counts = Sequence[int]
# Float sums of the same values in another order differ in the last bits.
_TOLERANCE = 1e-9
#: Wider, for totals added up from rounded steps.
_TOTAL_TOLERANCE = 1e-6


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


def _rng(seed: str) -> random.Random:
    return random.Random(int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], "big"))


def _sampled_sums(diffs: Sequence[float], seed: str) -> List[float]:
    rng = _rng(seed)
    return [sum(d if rng.random() < 0.5 else -d for d in diffs) for _ in range(SAMPLED_PATTERNS)]


def sign_flip(diffs: Sequence[float], seed: str = "") -> SignFlip:
    """The two-sided paired sign-flip test of ``mean(diffs) == 0``.

    Exact over all sign patterns of up to ``EXACT_MAX_TESTS`` tests that moved, else from a
    sample seeded by ``seed``, so the same comparison always gives the same answer.
    """
    k = len(diffs)
    if k == 0:
        return SignFlip(p=1.0, noise=0.0, exact=True)
    moved = [d for d in diffs if abs(d) > _TOLERANCE]
    exact = len(moved) <= EXACT_MAX_TESTS
    sums = _pattern_sums(moved) if exact else _sampled_sums(moved, seed)
    means = sorted((abs(s) / k for s in sums), reverse=True)
    observed = abs(sum(diffs)) / k
    p = sum(1 for m in means if m >= observed - _TOLERANCE) / len(means)
    # At most ALPHA of patterns may lie beyond the band: it ends at the first mean past them.
    allowed = math.floor(ALPHA * len(means) + _TOLERANCE)
    noise = means[min(allowed, len(means) - 1)]
    return SignFlip(p=p, noise=noise, exact=exact)


def uses_repeats(diffs: Sequence[float]) -> bool:
    """Too few tests for the sign-flip test, and enough of them moved to ask their repeats."""
    moved = sum(abs(d) > _TOLERANCE for d in diffs)
    return len(diffs) < MIN_TESTS and moved >= MIN_MOVED_ON_REPEATS


def _repeat_differences(before: Counts, after: Counts) -> Dict[float, float]:
    """The difference in one test's pass rate, and how likely each is, when its results are
    dealt to the two runs at random."""
    passed, n_before, n_after = before[0] + after[0], before[1], after[1]
    ways = math.comb(n_before + n_after, passed)
    return {
        x / n_after - (passed - x) / n_before: math.comb(n_after, x)
        * math.comb(n_before, passed - x)
        / ways
        for x in range(max(0, passed - n_before), min(passed, n_after) + 1)
    }


def shuffled_repeats(before: Sequence[Counts], after: Sequence[Counts]) -> SignFlip:
    """The two-sided exact test that each test's repeats passed as often in both runs.

    For a few tests, where flipping signs can't reach ``ALPHA``. It counts repeats, so it says
    whether these tests changed and nothing about others.
    """
    k = len(before)
    totals = {0.0: 1.0}
    for one_before, one_after in zip(before, after, strict=True):
        step: Dict[float, float] = {}
        for total, p in totals.items():
            for difference, chance in _repeat_differences(one_before, one_after).items():
                key = round(total + difference, 9)
                step[key] = step.get(key, 0.0) + p * chance
        totals = step
    observed = abs(sum(a[0] / a[1] - b[0] / b[1] for b, a in zip(before, after, strict=True)))
    sizes: Dict[float, float] = {}
    for total, chance in totals.items():
        sizes[abs(total)] = sizes.get(abs(total), 0.0) + chance
    p = sum(chance for size, chance in sizes.items() if size >= observed - _TOTAL_TOLERANCE)
    beyond, noise = 0.0, 0.0
    for size in sorted(sizes, reverse=True):
        beyond += sizes[size]
        if beyond > ALPHA + _TOLERANCE:
            noise = size / k
            break
    return SignFlip(p=min(p, 1.0), noise=noise, exact=True)


def can_show_a_change(tests: int, repeats: int) -> bool:
    """Whether ``tests`` that all go from failing to passing, in every repeat, get a verdict."""
    if tests >= MIN_TESTS:
        return True
    never, always = [(0, repeats)] * tests, [(repeats, repeats)] * tests
    return tests >= MIN_MOVED_ON_REPEATS and shuffled_repeats(never, always).p <= ALPHA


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


def _undecided(k: int) -> ComparisonVerdict:
    if k < MIN_TESTS:
        return ComparisonVerdict.TOO_FEW_TESTS
    return ComparisonVerdict.NOT_DISTINGUISHABLE


def metric_verdict(k: int, delta: float, p: float) -> ComparisonVerdict:
    if p <= ALPHA and delta > 0:
        return ComparisonVerdict.BETTER
    if p <= ALPHA and delta < 0:
        return ComparisonVerdict.WORSE
    return _undecided(k)


@dataclass(frozen=True)
class MetricOutcome:
    key: str
    delta: float
    p: float
    #: Test id -> how far its pass rate moved.
    moves: Mapping[str, float]

    @property
    def k(self) -> int:
        return len(self.moves)


def _moved(outcomes: Sequence[MetricOutcome]) -> List[str]:
    return sorted({t for o in outcomes for t, d in o.moves.items() if abs(d) > _TOLERANCE})


def counts_every_pattern(outcomes: Sequence[MetricOutcome]) -> bool:
    return len(_moved(outcomes)) <= EXACT_MAX_TESTS


def _joint_sums(outcomes: Sequence[MetricOutcome], seed: str) -> List[List[float]]:
    """Each metric's distance from 0 under the same sign patterns, the observed one first."""
    tests = _moved(outcomes)
    columns = [[o.moves.get(t, 0.0) for t in tests] for o in outcomes]
    if len(tests) <= EXACT_MAX_TESTS:
        # Flipping every sign gives the same distance, so the first test's can stay.
        sums = [[c[0]] if c else [0.0] for c in columns]
        for i in range(1, len(tests)):
            sums = [
                [s + c[i] for s in one] + [s - c[i] for s in one]
                for one, c in zip(sums, columns, strict=True)
            ]
    else:
        rng = _rng(seed)
        sums = [[sum(c)] for c in columns]
        twice = [[(1 << i, 2 * d) for i, d in enumerate(c) if d] for c in columns]
        for _ in range(SAMPLED_PATTERNS - 1):
            flipped = rng.getrandbits(len(tests))
            for one, steps in zip(sums, twice, strict=True):
                one.append(one[0] - sum(step for bit, step in steps if flipped & bit))
    return [[round(abs(s), 6) for s in one] for one in sums]


def _shares(distances: Sequence[float]) -> List[float]:
    """For each pattern, the share of patterns at least as far from 0."""
    counts = Counter(distances)
    sizes = sorted(counts, reverse=True)
    beyond = dict(zip(sizes, accumulate(counts[s] for s in sizes), strict=True))
    return [beyond[d] / len(distances) for d in distances]


def _sampling_error(p: float) -> float:
    """How far apart a sample can put the p-values of two metrics that moved alike (three
    standard errors)."""
    return 3 * math.sqrt(2 * p * (1 - p) / SAMPLED_PATTERNS)


def joint(outcomes: Sequence[MetricOutcome], seed: str = "") -> Dict[str, float]:
    """Each metric's p, adjusted for asking about all of them (Westfall and Young's step-down
    min-p). One sign per test flips all its metrics together, so metrics that move together
    count less than separate ones, which Holm's correction can't know."""
    if len(outcomes) == 1:
        return {outcomes[0].key: outcomes[0].p}
    exact = counts_every_pattern(outcomes)
    shares = [_shares(one) for one in _joint_sums(outcomes, seed)]
    order = sorted(range(len(outcomes)), key=lambda i: (shares[i][0], outcomes[i].key))
    smallest = [1.0] * len(shares[0]) if shares else []
    raw: Dict[int, float] = {}
    for i in reversed(order):
        smallest = [min(a, b) for a, b in zip(smallest, shares[i], strict=True)]
        p = shares[i][0]
        alike = _TOLERANCE if exact else _sampling_error(p)
        reached = sum(1 for s in smallest if s <= p + alike)
        raw[i] = reached / len(smallest)
    highest = accumulate((raw[i] for i in order), max)
    return {outcomes[i].key: p for i, p in zip(order, highest, strict=True)}


def overall_verdict(outcomes: Sequence[MetricOutcome], seed: str = "") -> ComparisonVerdict:
    """``worse`` when any metric is worse after the adjustment, ``better`` when at least one is
    better and none worse. Metrics with fewer than ``MIN_TESTS`` tests are adjusted with Holm's
    correction. They can make it ``better`` only when no metric has more tests, but can always
    make it ``worse``."""
    large = [o for o in outcomes if o.k >= MIN_TESTS]
    adjusted = holm({o.key: o.p for o in outcomes})
    adjusted.update(joint(large, seed))
    if any(adjusted[o.key] <= ALPHA and o.delta < 0 for o in outcomes):
        return ComparisonVerdict.WORSE
    testable = large or outcomes
    if any(adjusted[o.key] <= ALPHA and o.delta > 0 for o in testable):
        return ComparisonVerdict.BETTER
    return _undecided(max((o.k for o in testable), default=0))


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
