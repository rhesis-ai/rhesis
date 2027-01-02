"""A result that could not be saved is saved again, without running its test again."""

import uuid
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app import models
from rhesis.backend.jobs.execution.batch import runner
from rhesis.backend.jobs.execution.executors import results
from tests.backend.jobs.execution_lab.lab import Lab


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(runner, "_SAVE_RETRY_WAIT", 0)


@pytest.fixture
def judged(lab: Lab) -> str:
    return lab.add_requirement("judged", [lab.add_metric("Quality")])


def failing(times: int):
    """Make linking a result's rows fail, after its traces are stored and it is inserted."""
    store, calls = results.store_test_result_rows, []

    def store_rows(*args, **kwargs):
        calls.append(args)
        if len(calls) <= times:
            raise RuntimeError("database unavailable")
        return store(*args, **kwargs)

    return patch.object(results, "store_test_result_rows", store_rows)


@pytest.mark.parametrize("multi_turn", [False, True])
def test_the_answer_and_its_score_are_kept(lab: Lab, judged: str, multi_turn: bool):
    test = lab.add_test("hello", judged, multi_turn)
    run = lab.add_run([test])
    with failing(2):
        lab.execute(run)
    calls = 2 if multi_turn else 1
    assert len(lab.endpoint.calls) == calls
    assert len(lab.scored) == 1
    (row,) = lab.results(run)[test]
    assert "Quality" in row["metrics"]
    assert lab.traced_results(run) == {test: [row["id"]] * calls}


def test_the_first_turn_keeps_its_conversation(lab: Lab, judged: str):
    """The endpoint names the conversation in its first answer."""
    answer = lab.endpoint._answer

    def named(body):
        status, reply = answer(body)
        return status, {**reply, "conversation_id": "talk"}

    lab.endpoint._answer = named
    with lab.db() as db:
        endpoint = db.get(models.Endpoint, uuid.UUID(lab.endpoint_id))
        mapping = {**endpoint.response_mapping, "conversation_id": "$.conversation_id"}
        endpoint.response_mapping = mapping
    run = lab.add_run([lab.add_test("hello", judged, True)])
    with failing(1):
        lab.execute(run)
    with lab.db() as db:
        turns = db.query(models.Trace.conversation_id).filter(
            models.Trace.test_run_id == uuid.UUID(run), models.Trace.parent_span_id.is_(None)
        )
        assert [turn.conversation_id for turn in turns] == ["talk", "talk"]


def test_after_the_last_attempt_it_is_an_error(lab: Lab, judged: str):
    test = lab.add_test("hello", judged)
    run = lab.add_run([test])
    with failing(runner._SAVE_ATTEMPTS):
        lab.execute(run)
    assert len(lab.endpoint.calls) == 1
    (row,) = lab.results(run)[test]
    assert row["output"]["message"] == "Persist failed: database unavailable"
    assert lab.traced_results(run) == {test: [row["id"]]}


def test_files_survive_a_failed_save():
    """Saving takes the files out of the answer it is given."""
    from rhesis.backend.jobs.execution.batch import persist
    from tests.backend.jobs.execution_doubles import TEST_ID, make_context, single_turn_test

    seen = []

    def save(**kwargs):
        seen.append(kwargs["processed_result"].pop("output_files"))
        if len(seen) == 1:
            raise RuntimeError("database unavailable")

    args = (TEST_ID, single_turn_test(), {"output": "hi", "output_files": ["file"]}, {}, [], 1.0)
    with (
        patch.object(results, "create_test_result_record", save),
        patch.object(persist, "tick_progress"),
    ):
        with pytest.raises(RuntimeError):
            persist.persist_result(make_context(), *args, False, db=MagicMock())
        persist.persist_result(make_context(), *args, False, db=MagicMock())
    assert seen == [["file"]] * 2
