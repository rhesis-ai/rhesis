"""Tests for what an Architect turn waits on, and what ends the wait."""

import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.services.architect import waits
from rhesis.backend.app.services.architect.waits import (
    _is_over,
    _subject_of,
    on_job_finished,
    on_test_run_finished,
    register,
    session_for,
)

_CHAT_TASK_PATH = "rhesis.backend.jobs.architect.chat.architect_chat_task"
_JOB_LOOKUP = "rhesis.backend.app.crud.job.get_job_by_celery_task_id"

RUN_ID = "9a6bf725-0bd8-42d7-8f07-6217212f65b8"
TASK_ID = "f27a1f44-8282-41bb-94e9-ec9794133d62"


class _FakeRedis:
    """Enough Redis to sequence a whole wait, so ordering can be tested.

    ``pipeline()`` returns self and every use here executes straight away, so
    the writes need no queueing to behave the same.
    """

    def __init__(self):
        self.store: dict = {}

    def get(self, key):
        value = self.store.get(key)
        return value.encode() if isinstance(value, str) else value

    def set(self, key, value, ex=None):
        self.store[key] = value

    def delete(self, key):
        return 1 if self.store.pop(key, None) is not None else 0

    def exists(self, key):
        return key in self.store

    def decr(self, key):
        self.store[key] = int(self.store.get(key, 0)) - 1
        return self.store[key]

    def scan_iter(self, pattern, count=None):
        prefix = pattern.rstrip("*")
        return [k for k in list(self.store) if k.startswith(prefix)]

    def pipeline(self):
        return self

    def execute(self):
        return None


@pytest.fixture
def fake_redis():
    r = _FakeRedis()
    with patch.object(waits, "get_redis", return_value=r):
        yield r


@contextmanager
def _database(db=None):
    """Stand in for the session ``register`` and the run line open.

    A context manager like the real one, so a caller that iterates it instead
    fails here rather than in production.
    """
    session = db or MagicMock()

    @contextmanager
    def _open(**kwargs):
        yield session

    with patch("rhesis.backend.app.database.get_db_with_tenant_variables", _open):
        yield session


def _job(entity_type=None, entity_id=None, status="running"):
    return SimpleNamespace(entity_type=entity_type, entity_id=entity_id, status=status)


# ---------------------------------------------------------------------------
# What an id refers to
# ---------------------------------------------------------------------------


class TestSubjectOf:
    def test_a_task_that_started_a_run_waits_on_the_run(self):
        """The id the agent is handed by execute_test_set is this one."""
        with patch(_JOB_LOOKUP, return_value=_job("TestRun", RUN_ID)):
            assert _subject_of(MagicMock(), TASK_ID) == (RUN_ID, None)

    def test_a_job_about_anything_else_waits_on_itself(self):
        with patch(_JOB_LOOKUP, return_value=_job("TestSet", "ts-1", status="running")):
            assert _subject_of(MagicMock(), TASK_ID) == (None, "running")

    def test_a_run_id_waits_on_that_run(self):
        """The agent may name the run instead, and both must work."""
        with patch(_JOB_LOOKUP, return_value=None):
            with patch.object(waits, "_run_status", return_value="Progress"):
                assert _subject_of(MagicMock(), RUN_ID) == (RUN_ID, None)

    def test_an_id_that_matches_nothing_waits_as_a_job(self):
        with patch(_JOB_LOOKUP, return_value=None):
            with patch.object(waits, "_run_status", return_value=None):
                assert _subject_of(MagicMock(), "not-an-id") == (None, None)

    def test_an_id_that_matches_nothing_never_resumes_a_turn(self):
        assert _is_over(MagicMock(), None, None) is False


# ---------------------------------------------------------------------------
# Starting and ending a wait
# ---------------------------------------------------------------------------


class TestRegister:
    def test_a_run_wait_is_recorded_under_both_ids(self, fake_redis):
        """The agent names one, the run announces the other."""
        with _database(), patch(_JOB_LOOKUP, return_value=_job("TestRun", RUN_ID)):
            with patch.object(waits, "_run_status", return_value="Progress"):
                register("sess-1", [TASK_ID], "org-1", "user-1")

        assert fake_redis.store[f"arch:run:{RUN_ID}"] == TASK_ID
        context = json.loads(fake_redis.store[f"arch:task:{TASK_ID}"])
        assert context["session_id"] == "sess-1"
        assert context["run_id"] == RUN_ID
        assert fake_redis.store["arch:count:sess-1"] == 1

    @patch(_CHAT_TASK_PATH)
    def test_work_that_ended_during_the_turn_resumes_at_once(self, chat_task, fake_redis):
        """Reading the row is exact, where keeping results a while was a guess."""
        with _database(), patch(_JOB_LOOKUP, return_value=_job("TestRun", RUN_ID)):
            with patch.object(waits, "_run_status", return_value="Cancelled"):
                register("sess-1", [TASK_ID], "org-1", "user-1")

        chat_task.apply_async.assert_called_once()
        assert "Cancelled" in chat_task.apply_async.call_args.kwargs["kwargs"]["user_message"]

    @patch(_CHAT_TASK_PATH)
    def test_the_wait_is_recorded_before_anything_is_asked(self, chat_task, fake_redis):
        """An ending between the asking and the key would be announced to nobody."""
        seen = {}

        def _look(db, run_id, job_status):
            seen["recorded"] = fake_redis.exists(f"arch:run:{RUN_ID}")
            return False

        with _database(), patch(_JOB_LOOKUP, return_value=_job("TestRun", RUN_ID)):
            with patch.object(waits, "_run_status", return_value="Progress"):
                with patch.object(waits, "_is_over", side_effect=_look):
                    register("sess-1", [TASK_ID], "org-1", "user-1")

        assert seen["recorded"] is True

    @patch(_CHAT_TASK_PATH)
    def test_work_still_running_is_left_to_finish(self, chat_task, fake_redis):
        with _database(), patch(_JOB_LOOKUP, return_value=_job("TestSet", "ts-1", "running")):
            register("sess-1", [TASK_ID], "org-1", "user-1")

        chat_task.apply_async.assert_not_called()


class TestOnTestRunFinished:
    @patch(_CHAT_TASK_PATH)
    def test_the_run_ending_resumes_the_session(self, chat_task, fake_redis):
        with _database(), patch(_JOB_LOOKUP, return_value=_job("TestRun", RUN_ID)):
            with patch.object(waits, "_run_status", return_value="Progress"):
                register("sess-1", [TASK_ID], "org-1", "user-1")

        with _database(), patch.object(waits, "_run_line", return_value="3 passed"):
            on_test_run_finished(RUN_ID, "Completed", "org-1", "user-1")

        chat_task.apply_async.assert_called_once()
        assert "3 passed" in chat_task.apply_async.call_args.kwargs["kwargs"]["user_message"]

    @patch(_CHAT_TASK_PATH)
    def test_a_run_nobody_waits_on_is_ignored(self, chat_task, fake_redis):
        with _database():
            on_test_run_finished(RUN_ID, "Completed", "org-1", "user-1")
        chat_task.apply_async.assert_not_called()


class TestOnJobFinished:
    @patch(_CHAT_TASK_PATH)
    def test_a_job_wait_ends_with_the_job(self, chat_task, fake_redis):
        with _database(), patch(_JOB_LOOKUP, return_value=_job("TestSet", "ts-1", "running")):
            register("sess-1", [TASK_ID], "org-1", "user-1")

        on_job_finished(TASK_ID, "completed")
        chat_task.apply_async.assert_called_once()

    @patch(_CHAT_TASK_PATH)
    def test_the_job_that_starts_a_run_does_not_end_the_wait(self, chat_task, fake_redis):
        """This is what resumed a turn before any test had been scored."""
        with _database(), patch(_JOB_LOOKUP, return_value=_job("TestRun", RUN_ID)):
            with patch.object(waits, "_run_status", return_value="Progress"):
                register("sess-1", [TASK_ID], "org-1", "user-1")

        on_job_finished(TASK_ID, "completed")

        chat_task.apply_async.assert_not_called()
        assert fake_redis.exists(f"arch:task:{TASK_ID}")

    @patch(_CHAT_TASK_PATH)
    def test_a_job_nobody_waits_on_is_ignored(self, chat_task, fake_redis):
        on_job_finished("unknown", "completed")
        chat_task.apply_async.assert_not_called()


class TestSessionFor:
    def test_finds_the_session_watching_a_task(self, fake_redis):
        with _database(), patch(_JOB_LOOKUP, return_value=_job("TestSet", "ts-1", "running")):
            register("sess-1", [TASK_ID], "org-1", "user-1")
        assert session_for(TASK_ID) == "sess-1"

    def test_returns_none_for_a_task_nobody_watches(self, fake_redis):
        assert session_for("unknown") is None


class TestSeveralWaits:
    @patch(_CHAT_TASK_PATH)
    def test_the_session_resumes_once_the_last_one_ends(self, chat_task, fake_redis):
        jobs = {TASK_ID: _job("TestRun", RUN_ID), "gen-1": _job("TestSet", "ts-1", "running")}
        with _database(), patch(_JOB_LOOKUP, side_effect=lambda db, tid: jobs.get(tid)):
            with patch.object(waits, "_run_status", return_value="Progress"):
                register("sess-1", [TASK_ID, "gen-1"], "org-1", "user-1")

        on_job_finished("gen-1", "completed")
        chat_task.apply_async.assert_not_called()

        with _database(), patch.object(waits, "_run_line", return_value="3 passed"):
            on_test_run_finished(RUN_ID, "Completed", "org-1", "user-1")

        chat_task.apply_async.assert_called_once()
        message = chat_task.apply_async.call_args.kwargs["kwargs"]["user_message"]
        assert "3 passed" in message
        assert "gen-1 completed" in message
