"""compare_runs' runs_needed line: more repeats only when they can change the answer."""

import uuid
from types import SimpleNamespace

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.constants import BaselineKind
from rhesis.backend.app.services.dev_run import compare as compare_module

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


def test_every_moved_test_agreeing_is_already_a_verdict(compare):
    result = compare([0, 0, 0, 0, 1, 1, 1, 1], [1, 1, 1, 1, 2, 2, 1, 1])

    assert result["verdict"] == "better"
    assert "runs_needed" not in result
