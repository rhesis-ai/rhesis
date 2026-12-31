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


def test_a_metric_better_only_on_its_own_says_so(monkeypatch, compare):
    """Six tests settle one metric. With four, two more are needed, not "no metric moved"."""
    one_metric = _side

    def four_metrics(passed):
        side = one_metric(passed)
        for other in ("n", "o", "p"):
            side.names[other] = other
            for i in range(len(passed)):
                side.rates[other][f"test-{i}"] = [3, 3]
        return side

    monkeypatch.setitem(globals(), "_side", four_metrics)

    six, eight = compare([0] * 6, [3] * 6), compare([0] * 8, [3] * 8)

    assert (six["verdict"], six["metrics"][0]["verdict"]) == ("not_distinguishable", "better")
    assert six["runs_needed"] == (
        f"{METRIC} is better on its own, but with 4 metrics one can move by chance. "
        "Add tests: at least 8 have to move the same way on it."
    )
    assert eight["verdict"] == "better" and "runs_needed" not in eight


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
