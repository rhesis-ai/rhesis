"""A test that is stopped keeps the traces of the endpoint calls it finished."""

import time
from unittest.mock import patch

import pytest

from rhesis.backend.app.services.invokers.tracing import persist_deferred_traces
from rhesis.backend.jobs.execution.batch import persist
from tests.backend.jobs.execution_lab.lab import Lab

MODES = ["Parallel", "Sequential"]


@pytest.fixture
def judged(lab: Lab) -> str:
    return lab.add_requirement("judged", [lab.add_metric("Quality")])


@pytest.mark.parametrize("mode", MODES)
def test_a_conversation_over_its_time_limit(lab: Lab, judged: str, mode: str):
    """Its first turn was answered, and the second one is cut short."""
    talk = lab.add_test("stalls", judged, True)
    run = lab.add_run([talk], execution_mode=mode, per_test_timeout=1)
    lab.execute(run)
    (row,) = lab.results(run)[talk]
    assert row["output"]["message"].startswith("Per-test time limit reached (1s)")
    assert lab.traced_results(run) == {talk: [row["id"]]}


@pytest.mark.parametrize("mode", MODES)
def test_a_conversation_that_crashes(lab: Lab, judged: str, mode: str):
    """It runs again in the recovery round, and the last attempt's turns are kept."""
    talk = lab.add_test("crashes", judged, True)
    run = lab.add_run([talk], execution_mode=mode)
    lab.execute(run)
    assert len(lab.endpoint.calls) == 4
    (row,) = lab.results(run)[talk]
    assert row["output"]["message"] == "penelope crashed"
    assert lab.traced_results(run) == {talk: [row["id"]] * 2}


def test_a_cancelled_run(lab: Lab, judged: str):
    """One conversation is in its second turn. The others wait for a judge."""
    lab.model.seconds = 30
    talking = lab.add_test("stalls", None, True)
    talked = lab.add_test("book a room", judged, True)
    answered = lab.add_test("hello", judged)
    run = lab.add_run([talking, talked, answered])
    with patch("rhesis.backend.jobs.execution.batch.invocation._resolve_contract", usable):
        lab.cancel_after(run, 1.5)
        assert lab.execute(run)["status"] == "cancelled"
    assert lab.results(run) == {}
    assert lab.traced_results(run) == {talking: [None], talked: [None] * 2, answered: [None]}


def usable(ctx, test_id):
    """The slow model would hold up interpreting the tests too."""
    from rhesis.backend.app.services.test_interpretation import ContractResolution

    return ContractResolution(None, True)


def test_each_trial_keeps_its_own(lab: Lab, judged: str):
    talk = lab.add_test("stalls", judged, True)
    run = lab.add_run([talk], per_test_timeout=1, trials=2)
    lab.execute(run)
    rows = lab.results(run)[talk]
    assert len(rows) == 2
    assert sorted(lab.traced_results(run)[talk]) == sorted(row["id"] for row in rows)


def test_traces_that_cannot_be_saved_cost_no_result(lab: Lab, judged: str):
    """Nor the traces of the other tests."""
    broken, fine = (lab.add_test(f"{name} stalls", judged, True) for name in ("broken", "fine"))
    run = lab.add_run([broken, fine], per_test_timeout=1)

    def save(db, traces):
        if str(traces[0].otel_span.attributes["rhesis.test.id"]) == broken:
            raise RuntimeError("storage unavailable")
        persist_deferred_traces(db, traces)

    with patch("rhesis.backend.app.services.invokers.tracing.persist_deferred_traces", save):
        lab.execute(run)
    rows = lab.results(run)
    assert [len(rows[broken]), len(rows[fine])] == [1, 1]
    assert lab.traced_results(run) == {fine: [rows[fine][0]["id"]]}


def test_a_result_that_cannot_be_saved(lab: Lab, judged: str, monkeypatch):
    """Its error result still has the trace."""
    monkeypatch.setattr("rhesis.backend.jobs.execution.batch.runner._SAVE_RETRY_WAIT", 0)
    answered = lab.add_test("hello", judged)
    run = lab.add_run([answered])
    with patch(
        "rhesis.backend.jobs.execution.batch.writer.ResultWriter.save",
        side_effect=RuntimeError("database unavailable"),
    ):
        lab.execute(run)
    (row,) = lab.results(run)[answered]
    assert row["output"]["message"] == "Persist failed: database unavailable"
    assert lab.traced_results(run) == {answered: [row["id"]]}


def test_a_temporary_error_before_its_retry(lab: Lab, judged: str):
    """The run reaches its time limit while another test holds up the recovery round."""
    down = lab.add_test("down", judged)
    run = lab.add_run([down, lab.add_test("slow", judged)], invoke_max_attempts=1)
    with patch("rhesis.backend.jobs.execution.batch.run_deadline", lambda: time.monotonic() + 1.5):
        lab.execute(run)
    (row,) = lab.results(run)[down]
    assert lab.traced_results(run)[down] == [row["id"]]


def test_a_save_that_fails_while_the_run_is_stopped(lab: Lab, judged: str):
    answered = lab.add_test("hello", judged)
    run = lab.add_run([answered], recovery_rounds=0)
    save, calls = persist.persist_result, []

    def fails_once(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            time.sleep(2)
            raise RuntimeError("database unavailable")
        save(*args, **kwargs)

    with (
        patch.object(persist, "persist_result", fails_once),
        patch("rhesis.backend.jobs.execution.batch.run_deadline", lambda: time.monotonic() + 1.5),
    ):
        lab.execute(run)
    (row,) = lab.results(run)[answered]
    assert lab.traced_results(run) == {answered: [row["id"]]}
