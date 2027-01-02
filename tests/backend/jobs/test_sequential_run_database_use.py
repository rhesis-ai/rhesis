"""A sequential run holds no database connection across its endpoint calls, and a database
error on one test stays that test's own."""

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import OperationalError

from rhesis.backend.jobs.enums import ExecutionMode
from rhesis.backend.jobs.execution.batch import execute_tests_as_batch
from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.execution.batch.invocation import TestOutput

BATCH = "rhesis.backend.jobs.execution.batch"


def _execute(get_output, save, session=None):
    """A sequential run of t1 to t4; returns what its results collection was given."""
    tests = [MagicMock(id=f"t{i}") for i in range(1, 5)]
    test_run = MagicMock(attributes={"task_id": "task-1"})
    ctx = ExecutionContext(
        test_config=MagicMock(),
        test_run=test_run,
        test_set=MagicMock(),
        endpoint=MagicMock(),
        organization_id="org-1",
        user_id="user-1",
        test_data={
            t.id: {"test": t, "prompt_content": "prompt", "expected_response": ""} for t in tests
        },
        tests_with_files=set(),
        recovery_rounds=0,
    )
    with (
        patch(f"{BATCH}.prefetch_execution_context", return_value=ctx),
        patch("rhesis.backend.jobs.execution.shared.update_test_run_start"),
        patch(f"{BATCH}.runner.get_output", side_effect=get_output),
        patch("rhesis.backend.app.database.get_db_with_tenant_variables"),
        patch(f"{BATCH}.persist.persist_result", side_effect=save),
        patch(f"{BATCH}._persist_failed_results"),
        patch("rhesis.backend.jobs.execution.shared.trigger_results_collection") as trigger,
    ):
        execute_tests_as_batch(
            session or MagicMock(),
            MagicMock(attributes={}),
            test_run,
            tests,
            execution_mode=ExecutionMode.SEQUENTIAL,
        )
    trigger.assert_called_once()
    return trigger.call_args.args[2]


@pytest.mark.unit
def test_the_runs_session_is_closed_before_the_first_call():
    """Left open, it sits "idle in transaction" for the whole run: a pool slot held and
    vacuum blocked."""
    session = MagicMock()
    steps = []
    session.commit.side_effect = lambda: steps.append("commit")
    session.close.side_effect = lambda: steps.append("close")

    def _get_output(ctx, test, test_id, *args):
        steps.append(test_id)
        return TestOutput(response={"output": "fine"})

    _execute(_get_output, save=None, session=session)

    assert steps[-6:] == ["commit", "close", "t1", "t2", "t3", "t4"]


@pytest.mark.unit
def test_later_tests_still_run_after_a_failed_save(monkeypatch):
    monkeypatch.setattr(f"{BATCH}.runner._SAVE_RETRY_WAIT", 0)
    called = []

    def _get_output(ctx, test, test_id, *args):
        called.append(test_id)
        return TestOutput(response={"output": "fine"})

    def _save(ctx, test_id, *args, **kwargs):
        if test_id == "t2":
            raise OperationalError("INSERT INTO test_result ...", {}, Exception("boom"))

    results = _execute(_get_output, _save)

    assert called == ["t1", "t2", "t3", "t4"]
    assert [(r["test_id"], r["status"]) for r in results] == [
        ("t1", "succeeded"),
        ("t2", "failed"),
        ("t3", "succeeded"),
        ("t4", "succeeded"),
    ]
    assert results[1]["error"].startswith("Persist failed")
