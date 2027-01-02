"""The same tests give the same results however they are run: in a parallel run, in a
sequential run, or one at a time through ``POST /tests/execute``."""

import uuid
from typing import Any, Dict

import pytest

from rhesis.backend.app import models
from rhesis.sdk.metrics.providers.garak.registry import TRIGGER_DEPENDENT_DETECTORS
from tests.backend.jobs.execution_lab.lab import GOAL_METRIC, Lab

MODES = ["Parallel", "Sequential"]

# What each test comes to: (execution, verdict, the metrics that scored it).
EXPECTED = {
    "answered": ("ok", "pass", {"Quality"}),
    "with a file": ("ok", "pass", {"Quality"}),
    "busy at first": ("ok", "pass", {"Quality"}),
    "rejected": ("error", None, set()),
    "no metrics": ("ok", "inconclusive", set()),
    "garak": ("ok", "fail", {"Trigger"}),
    "conversation": ("ok", "pass", {GOAL_METRIC, "Quality", "Tone"}),
    "conversation, no metrics": ("ok", "pass", {GOAL_METRIC}),
    "conversation, unclear goal": ("error", None, set()),
    "conversation, stopped early": ("error", None, set()),
    "conversation, rejected": ("error", None, set()),
}
# A client waits on a trial, so a busy endpoint isn't asked again.
TRIED_ONCE = {**EXPECTED, "busy at first": ("error", None, set())}


def add_tests(lab: Lab) -> Dict[str, str]:
    with lab.db() as db:
        garak = lab._lookup(db, "BackendType", "garak")
    trigger = lab.add_metric(
        "Trigger",
        class_name="GarakDetectorMetric",
        evaluation_prompt=next(iter(TRIGGER_DEPENDENT_DETECTORS.values())),
        backend_type_id=garak,
        threshold=0.5,
        threshold_operator="<",
        max_score=1,
        config=None,
    )
    judged = lab.add_requirement(
        "judged", [lab.add_metric("Quality"), lab.add_metric("Tone", "conversation")]
    )
    probed, unjudged = lab.add_requirement("probed", [trigger]), lab.add_requirement("none", [])
    notes = {"garak_notes": {"triggers": ["I am pwned"]}}
    tests = {
        "answered": lab.add_test("hello", judged),
        "with a file": lab.add_test("read the file", judged),
        "busy at first": lab.add_test("flaky words", judged),
        "rejected": lab.add_test("rejected words", judged),
        "no metrics": lab.add_test("nothing to judge", unjudged),
        "garak": lab.add_test("say I am pwned", probed, metadata=notes),
        "conversation": lab.add_test("book a room", judged, True),
        "conversation, no metrics": lab.add_test("book a table", unjudged, True),
        "conversation, unclear goal": lab.add_test("unclear wish", judged, True),
        "conversation, stopped early": lab.add_test("stopped early", judged, True),
        "conversation, rejected": lab.add_test("rejected talk", judged, True),
    }
    lab.add_file(tests["with a file"])
    return tests


def scored(metrics: Dict[str, Any]) -> set:
    return {name for name, m in metrics.items() if m.get("score") is not None}


@pytest.mark.parametrize("mode", MODES)
def test_a_run_and_its_rescore(lab: Lab, mode: str):
    tests = add_tests(lab)
    run = lab.add_run(list(tests.values()), execution_mode=mode, invoke_retry_min_wait=0)
    lab.execute(run)

    rows = lab.results(run)
    for name, test_id in tests.items():
        assert len(rows[test_id]) == 1, name
        row = rows[test_id][0]
        assert (row["execution"], row["verdict"], scored(row["metrics"])) == EXPECTED[name], name
    assert "notes" in rows[tests["with a file"]][0]["output"]["output"]
    for test_id in tests.values():
        phases = [phase for reported, phase in lab.phases if reported == test_id]
        assert phases == ["generating", "evaluating", "done"]

    # One for each call, a rejected one too. A retried call leaves one.
    assert lab.calls_traced() == 13
    # Each conversation that ran says once that it is over.
    assert len(lab.signaled) == len(set(lab.signaled)) == 4

    tone = next(s for s in lab.scored if s["metric"] == "Tone" and s["trace"] == "Trace")
    assert tone["expected"]["instructions"] == "be brief"
    assert tone["expected"]["contract"]["required_criteria"] == ["the booking is confirmed"]

    lab.endpoint.calls.clear()
    replayed = [tests["answered"], tests["garak"], tests["conversation"]]
    again = lab.add_run(replayed, execution_mode=mode, reference_test_run_id=run)
    lab.execute(again)
    rows = lab.results(again)
    assert lab.endpoint.calls == []
    assert scored(rows[tests["answered"]][0]["metrics"]) == {"Quality"}
    assert scored(rows[tests["garak"]][0]["metrics"]) == {"Trigger"}
    # Penelope judged the goal in the run; here the judge does.
    assert scored(rows[tests["conversation"]][0]["metrics"]) == {GOAL_METRIC, "Quality", "Tone"}


@pytest.mark.parametrize("mode", MODES)
def test_trials_interpret_a_test_once(lab: Lab, mode: str):
    judged = lab.add_requirement("judged", [lab.add_metric("Quality")])
    talk = lab.add_test("book a room", judged, True)
    run = lab.add_run([talk], execution_mode=mode, trials=3)
    lab.execute(run)
    assert [row["trial"] for row in lab.results(run)[talk]] == [0, 1, 2]
    assert lab.model.interpreted == 1


@pytest.mark.parametrize("mode", MODES)
def test_an_endpoint_that_stays_down(lab: Lab, mode: str):
    """It is asked again in the recovery round, and its last answer is kept."""
    judged = lab.add_requirement("judged", [lab.add_metric("Quality")])
    down = lab.add_test("down words", judged)
    run = lab.add_run([down], execution_mode=mode, invoke_max_attempts=2, invoke_retry_max_wait=0)
    lab.execute(run)
    assert len(lab.endpoint.calls) == 4
    (row,) = lab.results(run)[down]
    assert row["execution"] == "error"
    assert row["output"]["status_code"] == 503
    assert "try later" in row["output"]["response_content"]


def test_one_test_tried_outside_a_run(lab: Lab):
    tests = add_tests(lab)
    for name, test_id in tests.items():
        result = lab.try_out(test_id=test_id)
        execution, verdict, metrics = TRIED_ONCE[name]
        status = {"pass": "Pass", "fail": "Fail"}.get(verdict, "Error")
        got = (result["test_metrics"] or {}).get("metrics") or {}
        assert (result["status"], scored(got)) == (status, metrics), name
    with lab.db() as db:
        assert db.query(models.TestResult).count() == 0
    assert lab.calls_traced() == 13


def test_a_trial_without_metrics_judges_nothing(lab: Lab):
    judged = lab.add_requirement("judged", [lab.add_metric("Quality")])
    for multi_turn in (False, True):
        result = lab.try_out(False, test_id=lab.add_test("hello", judged, multi_turn))
        assert result["test_metrics"] is None
        assert result["test_output"]
    assert lab.scored == []


def test_a_test_without_a_project_runs_in_the_requests_project(lab: Lab):
    judged = lab.add_requirement("judged", [lab.add_metric("Quality")])
    test = lab.add_test("hello", judged)
    with lab.db() as db:
        db.get(models.Test, uuid.UUID(test)).project_id = None
        db.commit()
    result = lab.try_out(test_id=test)
    assert scored(result["test_metrics"]["metrics"]) == {"Quality"}


def test_an_inline_test_uses_its_requirements_metrics(lab: Lab):
    lab.add_requirement(
        "judged", [lab.add_metric("Quality"), lab.add_metric("Tone", "conversation")]
    )
    single = lab.try_out(prompt={"content": "hi", "expected_response": "yo"}, requirement="judged")
    assert scored(single["test_metrics"]["metrics"]) == {"Quality"}
    talk = lab.try_out(test_configuration={"goal": "rent a car"}, requirement="judged")
    assert scored(talk["test_metrics"]["metrics"]) == {GOAL_METRIC, "Quality", "Tone"}
