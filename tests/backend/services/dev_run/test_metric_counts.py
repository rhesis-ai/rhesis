"""The run summary's counts per metric, and the metrics that judged nothing."""

from types import SimpleNamespace

from rhesis.backend.app.services.dev_run.summary import _metric_counts

SKIPPED = {
    "is_successful": None,
    "score": None,
    "not_applicable": True,
    "reason": "No retrieved context was recorded.",
}


def _result(**metrics):
    return SimpleNamespace(execution="ok", test_metrics={"metrics": metrics})


def test_a_metric_that_never_applied_is_listed_with_its_reason():
    passed = {"is_successful": True}
    rows, never = _metric_counts([_result(tone=passed, leaks=SKIPPED) for _ in range(3)])

    assert rows == [{"name": "tone", "passed": 3, "of": 3}]
    assert never == [{"name": "leaks", "count": 3, "reason": SKIPPED["reason"]}]


def test_a_metric_that_applied_to_some_results_counts_the_rest_apart():
    rows, never = _metric_counts([_result(leaks={"is_successful": False}), _result(leaks=SKIPPED)])

    assert rows == [{"name": "leaks", "passed": 0, "of": 1, "not_applicable": 1}]
    assert never == []
