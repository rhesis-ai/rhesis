"""The statistics behind compare_runs on fixed inputs: exact sign-flip p-values against a
brute-force count, the noise band, Holm's order, ties, all-zero differences and the
planning arithmetic."""

import itertools
import random

import pytest

from rhesis.backend.app.constants import ComparisonVerdict
from rhesis.backend.app.services.dev_run import noise
from rhesis.backend.app.services.dev_run.noise import MetricOutcome

pytestmark = pytest.mark.unit


def _brute_p(diffs):
    k = len(diffs)
    observed = abs(sum(diffs))
    hits = sum(
        1
        for signs in itertools.product((1, -1), repeat=k)
        if abs(sum(s * d for s, d in zip(signs, diffs, strict=True))) >= observed - 1e-9
    )
    return hits / 2**k


class TestSignFlip:
    @pytest.mark.parametrize(
        "diffs,p",
        [
            ([1.0] * 6, 2 / 64),
            ([1.0] * 5, 2 / 32),
            ([1.0] * 7, 2 / 128),
            ([1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.0], 2 / 64),
            ([0.5, -0.5], 1.0),
            ([1.0, 1.0, 1.0, -1.0], 10 / 16),
        ],
        ids=["six-ones", "five-ones", "seven-ones", "zero-ignored", "cancel", "three-one"],
    )
    def test_known_p_values(self, diffs, p):
        assert noise.sign_flip(diffs).p == pytest.approx(p)

    @pytest.mark.parametrize("seed", range(5), ids=lambda s: f"seed{s}")
    def test_matches_a_brute_force_count(self, seed):
        rng = random.Random(seed)
        diffs = [rng.choice([-1, -2 / 3, -1 / 3, 0, 1 / 3, 2 / 3, 1]) for _ in range(9)]
        assert noise.sign_flip(diffs).p == pytest.approx(_brute_p(diffs))

    def test_all_zero_differences_say_nothing(self):
        flip = noise.sign_flip([0.0] * 8)
        assert (flip.p, flip.noise) == (1.0, 0.0)

    def test_no_tests(self):
        assert noise.sign_flip([]).p == 1.0

    def test_ties_count_as_extreme(self):
        # Every pattern of equal magnitudes ties with the observed one at |mean| 0.
        assert noise.sign_flip([1.0, -1.0, 1.0, -1.0]).p == 1.0

    @pytest.mark.parametrize("k", [6, 8, 12], ids=lambda k: f"k{k}")
    def test_p_at_most_alpha_exactly_when_outside_the_noise(self, k):
        rng = random.Random(k)
        for _ in range(50):
            diffs = [rng.choice([-1, -0.5, 0, 0.5, 1]) for _ in range(k)]
            flip = noise.sign_flip(diffs)
            delta = abs(sum(diffs) / k)
            assert (flip.p <= noise.ALPHA) == (delta > flip.noise + 1e-9)

    def test_sampled_above_sixteen_tests_is_seeded(self):
        diffs = [0.3] * 20
        first, second = noise.sign_flip(diffs, "a:b"), noise.sign_flip(diffs, "a:b")
        assert not first.exact
        assert first == second
        assert first.p < 0.001

    def test_an_unchanged_rerun_is_rarely_called_a_change(self):
        """Two plays of the same agent: per-test pass rates from 3 repeats of a coin with
        each test's own pass chance. At most 5% (plus sampling slack) should differ."""
        rng = random.Random(7)
        called = 0
        runs = 400
        for _ in range(runs):
            chances = [rng.random() for _ in range(10)]
            diffs = [
                sum(rng.random() < c for _ in range(3)) / 3
                - sum(rng.random() < c for _ in range(3)) / 3
                for c in chances
            ]
            called += noise.sign_flip(diffs).p <= noise.ALPHA
        assert called / runs <= 0.07


class TestVerdicts:
    def test_too_few_tests_under_six_without_a_clear_change(self):
        assert noise.metric_verdict(5, 1.0, 0.0625) == ComparisonVerdict.TOO_FEW_TESTS
        assert noise.metric_verdict(5, 1.0, 0.01) == ComparisonVerdict.BETTER

    @pytest.mark.parametrize(
        "delta,p,verdict",
        [
            (0.3, 0.03, ComparisonVerdict.BETTER),
            (-0.3, 0.03, ComparisonVerdict.WORSE),
            (0.3, 0.2, ComparisonVerdict.NOT_DISTINGUISHABLE),
            (0.0, 1.0, ComparisonVerdict.NOT_DISTINGUISHABLE),
        ],
        ids=["better", "worse", "within-noise", "no-change"],
    )
    def test_metric_verdict(self, delta, p, verdict):
        assert noise.metric_verdict(8, delta, p) == verdict


class TestHolm:
    def test_adjusts_in_step_down_order(self):
        adjusted = noise.holm({"a": 0.01, "b": 0.04, "c": 0.03})
        assert adjusted == pytest.approx({"a": 0.03, "c": 0.06, "b": 0.06})

    def test_never_above_one_and_monotone(self):
        adjusted = noise.holm({"a": 0.5, "b": 0.6, "c": 0.01})
        assert adjusted["c"] == pytest.approx(0.03)
        assert adjusted["a"] == pytest.approx(1.0) and adjusted["b"] == pytest.approx(1.0)

    def test_equal_p_values_keep_a_stable_order(self):
        assert noise.holm({"b": 0.02, "a": 0.02}) == pytest.approx({"a": 0.04, "b": 0.04})

    def test_one_better_metric_survives_correction(self):
        outcomes = [MetricOutcome("a", 7, 0.5, 2 / 128), MetricOutcome("b", 7, 0.0, 1.0)]
        assert noise.overall_verdict(outcomes) == ComparisonVerdict.BETTER

    def test_a_lone_borderline_metric_does_not_survive(self):
        outcomes = [MetricOutcome(k, 8, 0.2, 0.04) for k in "abc"]
        assert noise.overall_verdict(outcomes) == ComparisonVerdict.NOT_DISTINGUISHABLE

    def test_any_worse_wins(self):
        outcomes = [MetricOutcome("a", 8, 0.5, 0.004), MetricOutcome("b", 8, -0.5, 0.004)]
        assert noise.overall_verdict(outcomes) == ComparisonVerdict.WORSE

    def test_only_small_metrics_is_too_few_tests(self):
        assert noise.overall_verdict([MetricOutcome("a", 3, 1.0, 0.25)]) == (
            ComparisonVerdict.TOO_FEW_TESTS
        )


class TestSettle:
    def test_small_differences_are_not_chased(self):
        assert noise.settle([0.5] * 8, [0.51] * 8, 0.01) is None

    def test_too_few_moved_tests_ask_for_tests_not_runs(self):
        # 5 of 7 moved: the smallest p over 5 signs is 2/32, so no repeat count reaches ALPHA.
        before = [1.0] * 7
        after = [6 / 8] * 5 + [1.0, 1.0]
        planned = noise.settle(before, after, -5 / 28)
        assert planned == noise.Settle(tests_changed=5, tests_needed=noise.MIN_TESTS)

    def test_tests_that_moved_against_the_change_do_not_count(self):
        # 6 moved, but one of them the other way: the best p over 5 agreeing signs is 2/32.
        before = [0.0] * 5 + [1.0, 0.0, 0.0]
        after = [1.0] * 5 + [2 / 3, 0.0, 0.0]
        planned = noise.settle(before, after, (5 - 1 / 3) / 8)
        assert planned == noise.Settle(tests_changed=5, tests_needed=noise.MIN_TESTS)

    def test_different_repeat_counts_still_ask_for_tests(self):
        # Baseline with 1 repeat, new run with 3, 10 tests: 4 moved up. The answer is more
        # tests, whatever repeats either side had.
        before = [0.0] * 4 + [1.0] * 6
        after = [1 / 3, 2 / 3, 1.0, 1.0] + [1.0] * 6
        planned = noise.settle(before, after, 3 / 10)
        assert planned == noise.Settle(tests_changed=4, tests_needed=noise.MIN_TESTS)

    def test_a_test_against_the_change_is_named_not_more_repeats(self):
        # A real run: 6 tests better, one 3/3 to 1/3, one unchanged; p 0.0625 at 3 repeats.
        before = [1 / 3, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 2 / 3]
        after = [1.0, 2 / 3, 1.0, 1.0, 1.0, 1.0, 1 / 3, 2 / 3]
        diffs = [a - b for a, b in zip(after, before, strict=True)]
        assert noise.sign_flip(diffs).p == pytest.approx(0.0625)
        planned = noise.settle(before, after, sum(diffs) / 8)
        assert planned == noise.Settle(against=(6,))

    @pytest.mark.parametrize("moved", range(noise.MIN_TESTS, noise.EXACT_MAX_TESTS + 1))
    def test_enough_tests_moving_one_way_always_reach_alpha(self, moved):
        # Why no close call asks for repeats: with no test against, p is 2 / 2^moved.
        rng = random.Random(moved)
        diffs = [rng.choice([1 / 3, 2 / 3, 1.0]) for _ in range(moved)]
        assert noise.sign_flip(diffs + [0.0, 0.0]).p <= noise.ALPHA


def _brute_shuffle_p(before, after):
    """Every way to deal each test's results to the two runs."""
    per_test = []
    for (passed_b, n_b), (passed_a, n_a) in zip(before, after, strict=True):
        results = [1] * (passed_b + passed_a) + [0] * (n_b + n_a - passed_b - passed_a)
        deals = itertools.combinations(range(n_b + n_a), n_a)
        ones = [sum(results[i] for i in deal) for deal in deals]
        per_test.append([o / n_a - (sum(results) - o) / n_b for o in ones])
    sums = [abs(sum(deal)) for deal in itertools.product(*per_test)]
    observed = abs(sum(a[0] / a[1] - b[0] / b[1] for b, a in zip(before, after, strict=True)))
    return sum(s >= observed - 1e-6 for s in sums) / len(sums)


class TestShuffledRepeats:
    @pytest.mark.parametrize(
        "before, after",
        [
            ([(0, 3)] * 3, [(3, 3)] * 3),
            ([(1, 3), (0, 3), (3, 3)], [(2, 3), (3, 3), (2, 3)]),
            ([(0, 2), (1, 3), (2, 2)], [(3, 3), (1, 2), (1, 3)]),
        ],
    )
    def test_matches_a_brute_force_count(self, before, after):
        assert noise.shuffled_repeats(before, after).p == pytest.approx(
            _brute_shuffle_p(before, after)
        )

    def test_nothing_changed(self):
        flip = noise.shuffled_repeats([(3, 3)] * 4, [(3, 3)] * 4)
        assert (flip.p, flip.noise) == (pytest.approx(1.0), 0.0)

    @pytest.mark.parametrize("changed", range(16))
    def test_significant_exactly_when_outside_the_noise(self, changed):
        """The band and p must never disagree: people read one and machines the other."""
        after = [(min(3, max(0, changed - 3 * i)), 3) for i in range(5)]
        flip = noise.shuffled_repeats([(0, 3)] * 5, after)
        assert (changed / 15 > flip.noise + 1e-9) == (flip.p <= noise.ALPHA)


@pytest.mark.parametrize(
    "tests, repeats, can",
    [(1, 10, False), (2, 10, False), (3, 3, True), (3, 1, False), (5, 1, False), (6, 1, True)],
)
def test_how_few_tests_can_show_a_change(tests, repeats, can):
    assert noise.can_show_a_change(tests, repeats) is can
