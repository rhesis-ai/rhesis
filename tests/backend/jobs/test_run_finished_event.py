"""A run announces its own ending, once, for every way it can end.

Two functions end a run: ``run.update_test_run_status``, when it is cancelled or
fails, and ``result_processor.update_test_run_status``, when its results are in.
Both have to say so. Anything waiting on a run reads this rather than guessing
from which Celery task happened to finish.

The announcement waits for the commit. ``update_item`` only flushes, so a
listener told on the flush would open its own session and not find the status
it was told about.
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.events.types import TestRunFinished
from rhesis.backend.jobs.enums import RunStatus
from rhesis.backend.jobs.execution import result_processor
from rhesis.backend.jobs.execution.run import update_test_run_status

_EMIT = "rhesis.backend.events.emit"
_STATUS = "rhesis.backend.jobs.execution.run.get_or_create_status"

_TERMINAL = [
    RunStatus.COMPLETED.value,
    RunStatus.PARTIAL.value,
    RunStatus.FAILED.value,
    RunStatus.CANCELLED.value,
]


def _run():
    return MagicMock(
        id=uuid4(),
        organization_id=uuid4(),
        project_id=None,
        user_id=uuid4(),
        attributes={},
    )


def _update(session, run, status):
    """Run the status update with everything but the announcement stubbed."""
    with patch("rhesis.backend.app.crud.test_run.update_test_run"):
        with patch(_STATUS, return_value=MagicMock(id=uuid4())):
            update_test_run_status(session, run, status)


@pytest.mark.parametrize("status", _TERMINAL)
def test_every_way_a_run_can_end_is_announced(status):
    session, run = Session(), _run()
    with patch(_EMIT) as emit:
        _update(session, run, status)
        session.commit()

    emit.assert_called_once()
    event = emit.call_args.args[0]
    assert isinstance(event, TestRunFinished)
    assert event.status == status
    assert event.entity_type == "test_run"
    assert event.entity_id == run.id
    assert event.organization_id == run.organization_id


def test_nothing_is_announced_before_the_commit():
    """A listener opens its own session, which a flush is not visible to."""
    session = Session()
    with patch(_EMIT) as emit:
        _update(session, _run(), RunStatus.COMPLETED.value)
        assert not emit.called
        session.commit()

    emit.assert_called_once()


def test_an_ending_rolled_back_is_never_announced():
    session = Session()
    with patch(_EMIT) as emit:
        _update(session, _run(), RunStatus.COMPLETED.value)
        session.rollback()

    assert not emit.called


@pytest.mark.parametrize("status", [RunStatus.QUEUED.value, RunStatus.PROGRESS.value])
def test_a_run_still_going_announces_nothing(status):
    session = Session()
    with patch(_EMIT) as emit:
        _update(session, _run(), status)
        session.commit()

    assert not emit.called


def test_two_runs_on_one_session_are_both_announced():
    """A batch settles several runs through the same session."""
    session, first, second = Session(), _run(), _run()
    with patch(_EMIT) as emit:
        _update(session, first, RunStatus.COMPLETED.value)
        _update(session, second, RunStatus.FAILED.value)
        session.commit()

    assert {call.args[0].entity_id for call in emit.call_args_list} == {first.id, second.id}


def test_a_listener_that_fails_does_not_fail_the_run():
    """A run's status is written whether or not anyone could be told."""
    session, run = Session(), _run()
    with patch("rhesis.backend.app.crud.test_run.update_test_run") as update:
        with patch(_STATUS, return_value=MagicMock(id=uuid4())):
            with patch(_EMIT, side_effect=RuntimeError("sink down")):
                update_test_run_status(session, run, RunStatus.COMPLETED.value)
                session.commit()

    update.assert_called_once()


@pytest.mark.parametrize("status", [RunStatus.COMPLETED.value, RunStatus.PARTIAL.value])
def test_a_run_whose_results_are_in_is_announced(test_db, db_test_run_running, status):
    """How nearly every run ends, and what an Architect turn waits for."""
    run = db_test_run_running
    with patch(_EMIT) as emit:
        result_processor.update_test_run_status(
            test_db, run, status, datetime.now(timezone.utc), None, lambda *_, **__: None
        )
        assert not emit.called
        test_db.commit()

    emit.assert_called_once()
    event = emit.call_args.args[0]
    assert (event.entity_id, event.status) == (run.id, status)
