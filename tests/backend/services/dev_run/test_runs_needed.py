"""compare_runs' runs_needed line: more repeats only when they can change the answer."""

import uuid
from types import SimpleNamespace

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.constants import BaselineKind
from rhesis.backend.app.services.dev_run import compare as compare_module
from rhesis.backend.app.services.dev_run.failures import reply_of

pytestmark = pytest.mark.unit

METRIC = "Matches the expected answer"


def _side(passed, repeats=3):
    """One run with one metric: ``passed[i]`` of ``repeats`` passed on test i."""
    side = compare_module.Side(
        run=models.TestRun(id=uuid.uuid4(), attributes={"repeats": repeats}), repeats=repeats
    )
    side.names["m"] = METRIC
    for i, count in enumerate(passed):
        test = f"test-{i}"
        side.rates["m"][test] = [count, repeats]
        side.tests[test] = [count, repeats]
        side.all_tests.add(test)
    return side


@pytest.fixture
def compare(monkeypatch):
    monkeypatch.setattr(
        compare_module, "test_labels", lambda db, ids: {t: f"Plan {t[-1]}" for t in ids}
    )
    monkeypatch.setattr(compare_module, "_code", lambda db, run: None)
    monkeypatch.setattr(compare_module, "_surface", lambda db, a, b: None)

    def run(before, after):
        _, result = compare_module.comparison_result(
            SimpleNamespace(), _side(before), _side(after), BaselineKind.PREVIOUS
        )
        return result

    return run


def test_a_test_that_got_worse_is_named_instead_of_more_repeats(compare):
    # 6 tests better, test 6 went 3/3 to 1/3, test 7 unchanged: p 0.0625.
    result = compare([1, 0, 0, 0, 0, 0, 3, 2], [3, 2, 3, 3, 3, 3, 1, 2])

    assert result["metrics"][0]["p"] == 0.0625
    assert result["runs_needed"] == (
        f"Plan 6 (3/3 to 1/3) moved against the rest on {METRIC}; check it first. "
        "More repeats settle this only if that move is noise."
    )
    assert result["settle"][0]["against"] == [{"test": "Plan 6", "before": "3/3", "after": "1/3"}]


def test_too_few_tests_moving_together_asks_for_tests(compare):
    result = compare([0, 0, 0, 0, 0, 3, 0, 0], [3, 3, 3, 3, 3, 2, 0, 0])

    assert "repeats=" not in result["runs_needed"]
    assert result["runs_needed"].startswith(f"Only 5 tests moved the same way on {METRIC}")


def test_a_clear_fix_on_few_tests_gets_a_verdict_for_those_tests(compare):
    result = compare([0] * 5, [3] * 5)

    assert (result["verdict"], result["metrics"][0]["verdict"]) == ("better", "better")
    assert result["runs_needed"].startswith("This covers only the 5 tests both runs have.")
    assert result["method"].startswith("Exact test on repeats")
    assert compare([3] * 5, [0] * 5)["verdict"] == "worse"


def _with_small_metric(small, side=_side):
    """A metric on 8 tests that didn't move, and one on 4 of them that passed ``small`` of 3."""
    side = side([3] * 8)
    side.names["n"] = "Refund policy"
    side.rates["n"] = {f"test-{i}": [small, 3] for i in range(4)}
    return side


@pytest.mark.parametrize(
    "before, after, overall, own",
    [(3, 0, "worse", "worse"), (0, 3, "not_distinguishable", "better")],
)
def test_a_big_change_on_a_metric_with_few_tests_is_said(
    monkeypatch, compare, before, after, overall, own
):
    monkeypatch.setitem(globals(), "_side", _with_small_metric)
    result = compare(before, after)

    verdicts = {m["name"]: m["verdict"] for m in result["metrics"]}
    assert (result["verdict"], verdicts["Refund policy"]) == (overall, own)
    if own == "better":
        assert result["runs_needed"].startswith("Refund policy is better on its own, but")


@pytest.mark.parametrize(
    "before, after",
    [([0] * 2, [3] * 2), ([0, 0, 3, 3], [3, 3, 3, 3]), ([1, 1, 1, 1, 1], [2, 2, 1, 1, 1])],
    ids=["two tests", "two of four moved", "small moves"],
)
def test_few_tests_without_a_clear_change_get_none(compare, before, after):
    result = compare(before, after)

    assert result["verdict"] == "too_few_tests"
    assert "add tests until at least 6 match" in result["runs_needed"]


def test_every_moved_test_agreeing_is_already_a_verdict(compare):
    result = compare([0, 0, 0, 0, 1, 1, 1, 1], [1, 1, 1, 1, 2, 2, 1, 1])

    assert result["verdict"] == "better"
    assert "runs_needed" not in result


def _several(*passed_by_metric):
    """One run with several metrics, and each test's repeats that passed all of them."""
    side = _side(passed_by_metric[0])
    for number, passed in enumerate(passed_by_metric[1:], 2):
        side.names[f"m{number}"] = f"Metric {number}"
        for i, count in enumerate(passed):
            side.rates[f"m{number}"][f"test-{i}"] = [count, 3]
    for i, counts in enumerate(zip(*passed_by_metric, strict=True)):
        side.tests[f"test-{i}"] = [min(counts), 3]
    return side


def test_failures_spread_over_metrics_add_up(monkeypatch, compare):
    fine = [3] * 9
    before = _several(fine, fine, fine)
    after = _several([0] * 3 + [3] * 6, [3] * 3 + [0] * 3 + [3] * 3, [3] * 6 + [0] * 3)
    monkeypatch.setitem(globals(), "_side", lambda side: side)

    result = compare(before, after)

    first, *metrics = result["metrics"]
    assert (result["verdict"], first["name"], first["verdict"]) == (
        "worse",
        "Passed every check",
        "worse",
    )
    assert (first["before"], first["after"]) == (1.0, 0.0)
    assert {m["verdict"] for m in metrics} == {"not_distinguishable"}
    assert "the 3 metrics and the repeats that passed every one" in result["method"]


def test_metrics_that_never_move_do_not_hide_a_change(monkeypatch, compare):
    fine = [3] * 6
    before, after = _several([0] * 6, fine, fine, fine), _several(fine, fine, fine, fine)
    monkeypatch.setitem(globals(), "_side", lambda side: side)

    assert compare(before, after)["verdict"] == "better"


def _on(metric_tests, every=None):
    """One run with each metric on its own tests: {test number: repeats passed}."""
    side = compare_module.Side(run=models.TestRun(id=uuid.uuid4(), attributes={}), repeats=3)
    for number, tests in enumerate(metric_tests):
        side.names[f"m{number}"] = f"Metric {number}"
        for test, count in tests.items():
            side.rates[f"m{number}"][f"test-{test}"] = [count, 3]
            side.all_tests.add(f"test-{test}")
    for test, count in (every or {}).items():
        side.tests[f"test-{test}"] = [count, 3]
    return side


def test_on_few_tests_the_extra_line_hides_no_verdict(monkeypatch, compare):
    """Metric 0 is fixed on four tests. Metric 1 stays as it was on four others."""
    monkeypatch.setitem(globals(), "_side", lambda side: side)
    first, second, fine = range(4), range(4, 8), dict.fromkeys(range(4, 8), 3)
    before = _on([dict.fromkeys(first, 0), fine], {**dict.fromkeys(first, 0), **fine})
    after = _on([dict.fromkeys(first, 3), fine], dict.fromkeys([*first, *second], 3))

    result = compare(before, after)

    assert (result["verdict"], result["metrics"][0]["name"]) == ("better", "Passed every check")


def test_drops_over_small_metrics_still_count_together(monkeypatch, compare):
    """Five metrics on four tests each: two of each four now fail, too few for one metric."""
    monkeypatch.setitem(globals(), "_side", lambda side: side)
    groups = [range(start, start + 4) for start in range(0, 20, 4)]
    dropped = [{t: 0 if t % 4 < 2 else 3 for t in tests} for tests in groups]
    before = _on([dict.fromkeys(tests, 3) for tests in groups], dict.fromkeys(range(20), 3))
    after = _on(dropped, {t: count for tests in dropped for t, count in tests.items()})

    result = compare(before, after)

    assert result["verdict"] == "worse"
    assert "runs_needed" not in result


def test_results_without_a_verdict_add_no_line(monkeypatch, compare):
    monkeypatch.setitem(globals(), "_side", lambda side: side)
    both = [{0: 3, 1: 3}, {0: 3, 1: 3}]

    names = [m["name"] for m in compare(_on(both), _on(both))["metrics"]]
    assert names == ["Metric 0", "Metric 1"]


def test_what_would_settle_it_names_the_line_that_moved():
    def measured(name, p):
        flip = SimpleNamespace(p=p, noise=0.3, exact=True)
        verdict = compare_module.noise.metric_verdict(8, -0.4, p)
        tests = [f"t{i}" for i in range(8)]
        return compare_module.Measured(name, name, [1.0] * 8, [0.6] * 8, flip, verdict, tests)

    text = compare_module._runs_needed(
        compare_module.ComparisonVerdict.NOT_DISTINGUISHABLE,
        [{"metric": "Tone", "tests_changed": 3, "tests_needed": 6}],
        [measured("Tone", 0.2), measured("Facts", 0.3)],
        [measured("Passed every check", 0.04)],
    )

    assert text.startswith("Passed every check is worse on its own, but with 2 metrics")


def test_one_metric_is_listed_alone(compare):
    assert [m["name"] for m in compare([3] * 6, [0] * 6)["metrics"]] == [METRIC]


@pytest.mark.parametrize(
    "output, reply",
    [
        ({"output": "Hi."}, "Hi."),
        (
            {"conversation_summary": [{"target_response": "Hi."}, {"target_response": "Bye."}]},
            "Bye.",
        ),
        ({"error": True}, None),
        (None, None),
    ],
)
def test_the_reply_in_a_stored_output(output, reply):
    assert reply_of(output) == reply
