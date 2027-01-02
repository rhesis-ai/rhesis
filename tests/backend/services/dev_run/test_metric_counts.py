"""The run summary's counts per metric, and the metrics that judged nothing."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from rhesis.backend.app.services.dev_run.summary import MAX_METRICS, _metric_counts, run_summary

SUMMARY = "rhesis.backend.app.services.dev_run.summary"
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


def test_the_summary_names_every_metric_that_never_applied():
    names = {f"metric {n}" for n in range(MAX_METRICS + 1)}
    result = SimpleNamespace(
        execution="ok",
        verdict="inconclusive",
        test_id="t",
        trial_index=0,
        test_metrics={"metrics": dict.fromkeys(names, SKIPPED)},
    )
    run = MagicMock(attributes={}, origin="regular")
    with (
        patch(f"{SUMMARY}.run_status", return_value="Completed"),
        patch(f"{SUMMARY}._results", return_value=[result]),
        patch(f"{SUMMARY}.held_out_tests", return_value=set()),
        patch(f"{SUMMARY}._costs", return_value=(None, None)),
        patch(f"{SUMMARY}._code", return_value=None),
        patch(f"{SUMMARY}._effects", return_value=None),
        patch(f"{SUMMARY}._warnings", return_value=[]),
        patch(f"{SUMMARY}._steps_warnings", return_value=[]),
        patch(f"{SUMMARY}._probe_warnings", return_value=[]),
    ):
        summary = run_summary(MagicMock(), run, failures=False)

    assert {metric["name"] for metric in summary["never_applied"]} == names
