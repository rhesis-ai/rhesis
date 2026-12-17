"""Tests for the signal-based architect task monitoring."""

import json
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.architect.monitor import (
    _drain_early_completions,
    _effective_ids,
    _on_task_done,
    _repoint_to_test_run,
    _resolve_awaiting_key,
    _resume_architect,
    _store_early_completion,
    _summarize_result,
    register_awaiting_tasks,
)

_CHAT_TASK_PATH = "rhesis.backend.jobs.architect.chat.architect_chat_task"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_redis():
    r = MagicMock()
    r.pipeline.return_value = r
    r.get.return_value = None
    r.exists.return_value = False
    r.scan_iter.return_value = []
    with patch(
        "rhesis.backend.jobs.architect.monitor._get_redis",
        return_value=r,
    ):
        yield r


# ---------------------------------------------------------------------------
# _summarize_result
# ---------------------------------------------------------------------------


class TestSummarizeResult:
    def test_successful_generation(self):
        summary = _summarize_result(
            "tid-1",
            "SUCCESS",
            {"test_set_id": "ts-1", "name": "Safety Tests", "test_count": 10},
        )
        assert "Safety Tests" in summary
        assert "10 tests" in summary
        assert "test_set_id=ts-1" in summary

    def test_successful_generation_alt_keys(self):
        summary = _summarize_result(
            "tid-1b",
            "SUCCESS",
            {"test_set_id": "ts-2", "test_set_name": "Accuracy", "num_tests_generated": 20},
        )
        assert "Accuracy" in summary
        assert "20 tests" in summary

    def test_successful_execution(self):
        summary = _summarize_result(
            "tid-2",
            "SUCCESS",
            {
                "test_run_id": "tr-1",
                "test_set_name": "Safety Tests",
                "total_tests": 10,
                "tests_passed": 8,
                "tests_failed": 2,
            },
        )
        assert "test_run_id=tr-1" in summary
        assert "Safety Tests" in summary
        assert "8 passed" in summary
        assert "2 failed" in summary

    def test_a_dispatch_result_is_not_reported_as_a_finished_run(self):
        """execute_test_configuration names the run it started, with no counts.

        Reporting that as a finished run told the agent the tests were done
        while they were still running.
        """
        summary = _summarize_result("tid-2b", "SUCCESS", {"test_run_id": "tr-2"})
        assert "passed" not in summary
        assert "out of" not in summary

    def test_successful_generic_result(self):
        summary = _summarize_result("tid-3", "SUCCESS", {"some_key": "val"})
        assert "tid-3" in summary
        assert "completed" in summary

    def test_failed_result(self):
        summary = _summarize_result("tid-4", "FAILURE", "timeout")
        assert "tid-4" in summary
        assert "failed" in summary
        assert "timeout" in summary

    def test_failed_result_none(self):
        summary = _summarize_result("tid-5", "FAILURE", None)
        assert "unknown error" in summary


# ---------------------------------------------------------------------------
# register_awaiting_tasks
# ---------------------------------------------------------------------------


class TestRegisterAwaitingTasks:
    def test_stores_keys_in_redis(self, mock_redis):
        register_awaiting_tasks(
            session_id="sess-1",
            task_ids=["tid-a", "tid-b"],
            org_id="org-1",
            user_id="user-1",
            auto_approve=True,
        )

        pipe = mock_redis.pipeline.return_value
        set_calls = [c for c in pipe.method_calls if c[0] == "set"]
        assert len(set_calls) == 3  # 2 task keys + 1 count key

        count_call = set_calls[-1]
        assert count_call[1][0] == "arch:count:sess-1"
        assert count_call[1][1] == 2

        pipe.execute.assert_called_once()

    def test_context_includes_session_info(self, mock_redis):
        register_awaiting_tasks(
            session_id="sess-2",
            task_ids=["tid-c"],
            org_id="org-2",
            user_id="user-2",
        )

        pipe = mock_redis.pipeline.return_value
        set_calls = [c for c in pipe.method_calls if c[0] == "set"]
        ctx = json.loads(set_calls[0][1][1])
        assert ctx["session_id"] == "sess-2"
        assert ctx["org_id"] == "org-2"
        assert ctx["user_id"] == "user-2"
        assert ctx["auto_approve"] is False

    def test_context_includes_project_id(self, mock_redis):
        register_awaiting_tasks(
            session_id="sess-3",
            task_ids=["tid-d"],
            org_id="org-3",
            user_id="user-3",
            project_id="proj-1",
        )

        pipe = mock_redis.pipeline.return_value
        set_calls = [c for c in pipe.method_calls if c[0] == "set"]
        ctx = json.loads(set_calls[0][1][1])
        assert ctx["project_id"] == "proj-1"

    def test_context_project_id_defaults_to_none(self, mock_redis):
        register_awaiting_tasks(
            session_id="sess-4",
            task_ids=["tid-e"],
            org_id="org-4",
            user_id="user-4",
        )

        pipe = mock_redis.pipeline.return_value
        set_calls = [c for c in pipe.method_calls if c[0] == "set"]
        ctx = json.loads(set_calls[0][1][1])
        assert ctx["project_id"] is None


# ---------------------------------------------------------------------------
# _resolve_awaiting_key
# ---------------------------------------------------------------------------


class TestResolveAwaitingKey:
    def test_direct_task_id_match(self, mock_redis):
        mock_redis.exists.return_value = True
        key = _resolve_awaiting_key(mock_redis, "tid-1", {})
        assert key == "arch:task:tid-1"

    def test_no_match_returns_none(self, mock_redis):
        mock_redis.exists.return_value = False
        key = _resolve_awaiting_key(mock_redis, "tid-1", {})
        assert key is None

    def test_fallback_to_test_run_id_with_execution_status(self, mock_redis):
        """collect_results returns execution_status — triggers fallback."""

        def _exists(key):
            return key == "arch:task:tr-run-1"

        mock_redis.exists.side_effect = _exists
        key = _resolve_awaiting_key(
            mock_redis,
            "collect-xyz",
            {
                "test_run_id": "tr-run-1",
                "execution_status": "Complete",
                "tests_passed": 8,
            },
        )
        assert key == "arch:task:tr-run-1"

    def test_no_fallback_without_execution_status(self, mock_redis):
        """execute_test_configuration also has test_run_id but no
        execution_status — must NOT match to avoid premature resume."""

        def _exists(key):
            return key == "arch:task:tr-run-1"

        mock_redis.exists.side_effect = _exists
        key = _resolve_awaiting_key(
            mock_redis,
            "parent-task-xyz",
            {"test_run_id": "tr-run-1", "execution_mode": "parallel"},
        )
        assert key is None

    def test_no_fallback_when_retval_not_dict(self, mock_redis):
        mock_redis.exists.return_value = False
        key = _resolve_awaiting_key(mock_redis, "tid-1", "string-result")
        assert key is None

    def test_no_fallback_when_test_run_id_absent(self, mock_redis):
        mock_redis.exists.return_value = False
        key = _resolve_awaiting_key(mock_redis, "tid-1", {"other": "val"})
        assert key is None


# ---------------------------------------------------------------------------
# _on_task_done signal handler
# ---------------------------------------------------------------------------


class TestOnTaskDone:
    def test_ignores_non_awaited_tasks(self, mock_redis):
        mock_redis.exists.return_value = False
        _on_task_done(task_id="random-task", state="SUCCESS", retval={})
        mock_redis.decr.assert_not_called()

    def test_ignores_none_task_id(self, mock_redis):
        _on_task_done(task_id=None, state="SUCCESS", retval={})
        mock_redis.exists.assert_not_called()

    def test_decrements_counter_on_direct_task_match(self, mock_redis):
        ctx = json.dumps(
            {
                "session_id": "sess-1",
                "org_id": "org-1",
                "user_id": "user-1",
                "auto_approve": False,
            }
        )
        mock_redis.exists.return_value = True
        mock_redis.get.return_value = ctx.encode()
        mock_redis.decr.return_value = 1

        _on_task_done(
            task_id="tid-a",
            state="SUCCESS",
            retval={"test_set_id": "ts-1", "name": "X", "test_count": 5},
        )

        mock_redis.delete.assert_called_with("arch:task:tid-a")
        mock_redis.set.assert_called_once()
        result_key = mock_redis.set.call_args[0][0]
        assert result_key == "arch:result:sess-1:tid-a"
        mock_redis.decr.assert_called_once_with("arch:count:sess-1")

    @patch("rhesis.backend.jobs.architect.monitor._resume_architect")
    def test_matches_via_test_run_id_in_result(self, mock_resume, mock_redis):
        """collect_results carries test_run_id — match via alt key."""
        ctx = json.dumps(
            {
                "session_id": "sess-1",
                "org_id": "org-1",
                "user_id": "user-1",
                "auto_approve": False,
            }
        )

        def _exists_side_effect(key):
            return key == "arch:task:tr-run-1"

        mock_redis.exists.side_effect = _exists_side_effect
        mock_redis.get.return_value = ctx.encode()
        mock_redis.decr.return_value = 0

        _on_task_done(
            task_id="collect-task-xyz",
            state="SUCCESS",
            retval={
                "test_run_id": "tr-run-1",
                "execution_status": "Complete",
                "tests_passed": 4,
                "tests_failed": 6,
            },
        )

        mock_redis.delete.assert_called_with("arch:task:tr-run-1")
        mock_redis.decr.assert_called_once_with("arch:count:sess-1")
        mock_resume.assert_called_once()

    @patch("rhesis.backend.jobs.architect.monitor._resume_architect")
    def test_resumes_when_counter_hits_zero(self, mock_resume, mock_redis):
        ctx = json.dumps(
            {
                "session_id": "sess-1",
                "org_id": "org-1",
                "user_id": "user-1",
                "auto_approve": True,
            }
        )
        mock_redis.exists.return_value = True
        mock_redis.get.return_value = ctx.encode()
        mock_redis.decr.return_value = 0

        _on_task_done(task_id="tid-last", state="SUCCESS", retval={})

        mock_resume.assert_called_once()
        call_args = mock_resume.call_args
        assert call_args[0][0] == "sess-1"
        assert call_args[0][1]["auto_approve"] is True

    @patch("rhesis.backend.jobs.architect.monitor._resume_architect")
    def test_does_not_resume_while_tasks_remain(self, mock_resume, mock_redis):
        ctx = json.dumps(
            {
                "session_id": "sess-1",
                "org_id": "org-1",
                "user_id": "user-1",
                "auto_approve": False,
            }
        )
        mock_redis.exists.return_value = True
        mock_redis.get.return_value = ctx.encode()
        mock_redis.decr.return_value = 2

        _on_task_done(task_id="tid-first", state="SUCCESS", retval={})

        mock_resume.assert_not_called()

    def test_stores_failed_task_result(self, mock_redis):
        ctx = json.dumps(
            {
                "session_id": "sess-1",
                "org_id": "org-1",
                "user_id": "user-1",
                "auto_approve": False,
            }
        )
        mock_redis.exists.return_value = True
        mock_redis.get.return_value = ctx.encode()
        mock_redis.decr.return_value = 1

        _on_task_done(task_id="tid-f", state="FAILURE", retval="LLM timeout")

        stored = json.loads(mock_redis.set.call_args[0][1])
        assert stored["state"] == "FAILURE"
        assert stored["result"] == "LLM timeout"


# ---------------------------------------------------------------------------
# _resume_architect
# ---------------------------------------------------------------------------


class TestResumeArchitect:
    @patch(_CHAT_TASK_PATH)
    def test_dispatches_architect_with_results(self, mock_chat_task, mock_redis):
        mock_redis.scan_iter.return_value = [
            b"arch:result:sess-1:tid-a",
            b"arch:result:sess-1:tid-b",
        ]
        mock_redis.get.side_effect = [
            json.dumps(
                {
                    "task_id": "tid-a",
                    "state": "SUCCESS",
                    "result": {"test_set_id": "ts-1", "name": "Set A", "test_count": 5},
                }
            ).encode(),
            json.dumps(
                {
                    "task_id": "tid-b",
                    "state": "SUCCESS",
                    "result": {"test_run_id": "tr-1", "execution_status": "Complete"},
                }
            ).encode(),
        ]

        context = {
            "session_id": "sess-1",
            "org_id": "org-1",
            "user_id": "user-1",
            "auto_approve": True,
        }

        _resume_architect("sess-1", context, mock_redis)

        mock_chat_task.apply_async.assert_called_once()
        kw = mock_chat_task.apply_async.call_args.kwargs
        msg = kw["kwargs"]["user_message"]
        assert "[TASK_COMPLETED]" in msg
        assert "Set A" in msg
        assert "test_run_id=tr-1" in msg
        assert kw["kwargs"]["auto_approve"] is True
        assert kw["headers"]["organization_id"] == "org-1"

    @patch(_CHAT_TASK_PATH)
    def test_cleans_up_redis_keys(self, mock_chat_task, mock_redis):
        mock_redis.scan_iter.return_value = [b"arch:result:sess-2:tid-x"]
        mock_redis.get.return_value = json.dumps(
            {
                "task_id": "tid-x",
                "state": "SUCCESS",
                "result": {},
            }
        ).encode()

        _resume_architect(
            "sess-2",
            {"session_id": "sess-2", "org_id": "", "user_id": ""},
            mock_redis,
        )

        delete_calls = [c for c in mock_redis.method_calls if c[0] == "delete"]
        deleted_keys = [c[1][0] for c in delete_calls]
        assert b"arch:result:sess-2:tid-x" in deleted_keys
        assert "arch:count:sess-2" in deleted_keys

    @patch(_CHAT_TASK_PATH)
    def test_forwards_project_id_in_headers(self, mock_chat_task, mock_redis):
        mock_redis.scan_iter.return_value = [b"arch:result:sess-3:tid-y"]
        mock_redis.get.return_value = json.dumps(
            {
                "task_id": "tid-y",
                "state": "SUCCESS",
                "result": {},
            }
        ).encode()

        context = {
            "session_id": "sess-3",
            "org_id": "org-1",
            "user_id": "user-1",
            "project_id": "proj-1",
        }

        _resume_architect("sess-3", context, mock_redis)

        kw = mock_chat_task.apply_async.call_args.kwargs
        assert kw["headers"]["project_id"] == "proj-1"

    @patch(_CHAT_TASK_PATH)
    def test_project_id_defaults_to_empty_string(self, mock_chat_task, mock_redis):
        mock_redis.scan_iter.return_value = [b"arch:result:sess-4:tid-z"]
        mock_redis.get.return_value = json.dumps(
            {
                "task_id": "tid-z",
                "state": "SUCCESS",
                "result": {},
            }
        ).encode()

        context = {
            "session_id": "sess-4",
            "org_id": "org-1",
            "user_id": "user-1",
        }

        _resume_architect("sess-4", context, mock_redis)

        kw = mock_chat_task.apply_async.call_args.kwargs
        assert kw["headers"]["project_id"] == ""


# ---------------------------------------------------------------------------
# _store_early_completion
# ---------------------------------------------------------------------------


class TestStoreEarlyCompletion:
    def test_stores_under_task_id_and_test_run_id(self, mock_redis):
        pipe = mock_redis.pipeline.return_value
        keys = _store_early_completion(
            mock_redis,
            "celery-abc",
            "SUCCESS",
            {"test_run_id": "tr-1", "execution_status": "Complete"},
        )
        assert "arch:early:celery-abc" in keys
        assert "arch:early:tr-1" in keys
        set_calls = [c for c in pipe.method_calls if c[0] == "set"]
        assert len(set_calls) == 2
        pipe.execute.assert_called_once()

    def test_stores_only_task_id_when_run_id_same(self, mock_redis):
        pipe = mock_redis.pipeline.return_value
        keys = _store_early_completion(
            mock_redis,
            "tr-1",
            "SUCCESS",
            {"test_run_id": "tr-1", "execution_status": "Complete"},
        )
        assert keys == ["arch:early:tr-1"]
        set_calls = [c for c in pipe.method_calls if c[0] == "set"]
        assert len(set_calls) == 1

    def test_a_dispatch_result_leaves_a_note_not_a_completion(self, mock_redis):
        """execute_test_configuration carries test_run_id but no counts.

        Storing it as a completion resumed the agent with nothing to read, so
        it leaves the run id instead and a later registration follows it.
        """
        keys = _store_early_completion(
            mock_redis,
            "celery-exec",
            "SUCCESS",
            {"test_run_id": "tr-1", "execution_mode": "sequential"},
        )
        assert keys == []
        mock_redis.set.assert_called_once()
        assert mock_redis.set.call_args.args[0] == "arch:repoint:celery-exec"
        assert mock_redis.set.call_args.args[1] == "tr-1"

    def test_skips_non_dict_retval(self, mock_redis):
        keys = _store_early_completion(mock_redis, "tid", "SUCCESS", "string")
        assert keys == []

    def test_skips_dict_without_run_or_set_id(self, mock_redis):
        keys = _store_early_completion(mock_redis, "tid", "SUCCESS", {"other": 1})
        assert keys == []

    def test_stores_for_generation_result(self, mock_redis):
        keys = _store_early_completion(
            mock_redis,
            "celery-gen",
            "SUCCESS",
            {"test_set_id": "ts-1", "name": "Safety", "test_count": 10},
        )
        assert "arch:early:celery-gen" in keys
        assert len(keys) == 1  # test_set_id not stored as alt key

    def test_stored_data_contains_result(self, mock_redis):
        pipe = mock_redis.pipeline.return_value
        retval = {"test_run_id": "tr-1", "tests_passed": 5}
        _store_early_completion(mock_redis, "celery-x", "SUCCESS", retval)

        set_calls = [c for c in pipe.method_calls if c[0] == "set"]
        data = json.loads(set_calls[0][1][1])
        assert data["task_id"] == "celery-x"
        assert data["state"] == "SUCCESS"
        assert data["result"]["tests_passed"] == 5


# ---------------------------------------------------------------------------
# _drain_early_completions
# ---------------------------------------------------------------------------


class TestDrainEarlyCompletions:
    @patch("rhesis.backend.jobs.architect.monitor._resume_architect")
    def test_drains_single_early_result(self, mock_resume, mock_redis):
        early_data = json.dumps(
            {
                "task_id": "celery-abc",
                "state": "SUCCESS",
                "result": {"test_run_id": "tr-1", "tests_passed": 5},
            }
        )
        mock_redis.get.return_value = early_data.encode()
        mock_redis.delete.return_value = 1  # claim succeeds
        mock_redis.decr.return_value = 0

        context = {
            "session_id": "sess-1",
            "org_id": "org-1",
            "user_id": "user-1",
            "auto_approve": False,
            "project_id": None,
        }

        _drain_early_completions(mock_redis, "sess-1", ["tr-1"], context)

        mock_redis.set.assert_called_once()
        result_key = mock_redis.set.call_args[0][0]
        assert result_key == "arch:result:sess-1:celery-abc"

        mock_redis.decr.assert_called_once_with("arch:count:sess-1")
        mock_resume.assert_called_once_with("sess-1", context, mock_redis)

    @patch("rhesis.backend.jobs.architect.monitor._resume_architect")
    def test_skips_when_no_early_result(self, mock_resume, mock_redis):
        mock_redis.get.return_value = None

        _drain_early_completions(
            mock_redis,
            "sess-1",
            ["tr-1"],
            {"session_id": "sess-1", "org_id": "", "user_id": ""},
        )

        mock_redis.decr.assert_not_called()
        mock_resume.assert_not_called()

    @patch("rhesis.backend.jobs.architect.monitor._resume_architect")
    def test_skips_when_claim_fails(self, mock_resume, mock_redis):
        """If _on_task_done's re-check already consumed arch:task, skip."""
        early_data = json.dumps(
            {
                "task_id": "celery-abc",
                "state": "SUCCESS",
                "result": {"test_run_id": "tr-1"},
            }
        )
        mock_redis.get.return_value = early_data.encode()
        mock_redis.delete.return_value = 0  # claim fails

        _drain_early_completions(
            mock_redis,
            "sess-1",
            ["tr-1"],
            {"session_id": "sess-1", "org_id": "", "user_id": ""},
        )

        mock_redis.set.assert_not_called()
        mock_redis.decr.assert_not_called()
        mock_resume.assert_not_called()

    @patch("rhesis.backend.jobs.architect.monitor._resume_architect")
    def test_does_not_resume_while_tasks_remain(self, mock_resume, mock_redis):
        early_data = json.dumps(
            {
                "task_id": "celery-abc",
                "state": "SUCCESS",
                "result": {"test_run_id": "tr-1"},
            }
        )
        mock_redis.get.return_value = early_data.encode()
        mock_redis.delete.return_value = 1
        mock_redis.decr.return_value = 1  # one task still pending

        _drain_early_completions(
            mock_redis,
            "sess-1",
            ["tr-1", "tr-2"],
            {"session_id": "sess-1", "org_id": "", "user_id": ""},
        )

        mock_resume.assert_not_called()


# ---------------------------------------------------------------------------
# _on_task_done — early completion path
# ---------------------------------------------------------------------------


class TestOnTaskDoneEarlyCompletion:
    @patch("rhesis.backend.jobs.architect.monitor._store_early_completion")
    def test_stores_early_result_when_no_match(self, mock_store, mock_redis):
        """When no arch:task key exists, execution results are stashed."""
        mock_redis.exists.return_value = False
        mock_store.return_value = ["arch:early:celery-abc"]

        _on_task_done(
            task_id="celery-abc",
            state="SUCCESS",
            retval={"test_run_id": "tr-1", "execution_status": "Complete"},
        )

        mock_store.assert_called_once()
        args = mock_store.call_args
        assert args[0][1] == "celery-abc"
        assert args[0][2] == "SUCCESS"

    @patch("rhesis.backend.jobs.architect.monitor._process_task_completion")
    @patch("rhesis.backend.jobs.architect.monitor._store_early_completion")
    def test_recheck_processes_if_registration_appeared(self, mock_store, mock_process, mock_redis):
        """After storing early, re-check finds registration and processes."""
        call_count = [0]

        def _exists_side_effect(key):
            call_count[0] += 1
            # First two calls (resolve_awaiting_key): no match
            # Third call (re-check resolve_awaiting_key): match
            return call_count[0] > 2

        mock_redis.exists.side_effect = _exists_side_effect
        mock_store.return_value = ["arch:early:celery-abc"]

        _on_task_done(
            task_id="celery-abc",
            state="SUCCESS",
            retval={"test_run_id": "tr-1", "execution_status": "Complete"},
        )

        mock_store.assert_called_once()
        mock_process.assert_called_once()
        # Early keys cleaned up
        mock_redis.delete.assert_any_call("arch:early:celery-abc")

    @patch("rhesis.backend.jobs.architect.monitor._store_early_completion")
    def test_no_early_storage_for_plain_results(self, mock_store, mock_redis):
        """Tasks without test_run_id/test_set_id don't get stashed."""
        mock_redis.exists.return_value = False
        mock_store.return_value = []

        _on_task_done(task_id="random-task", state="SUCCESS", retval={})

        mock_store.assert_called_once()


# ---------------------------------------------------------------------------
# register_awaiting_tasks — with early completions
# ---------------------------------------------------------------------------


class TestRegisterWithEarlyCompletions:
    @patch("rhesis.backend.jobs.architect.monitor._drain_early_completions")
    def test_calls_drain_after_registration(self, mock_drain, mock_redis):
        register_awaiting_tasks(
            session_id="sess-1",
            task_ids=["tr-1"],
            org_id="org-1",
            user_id="user-1",
        )

        mock_drain.assert_called_once()
        args = mock_drain.call_args[0]
        assert args[1] == "sess-1"
        assert args[2] == ["tr-1"]
        context = args[3]
        assert context["session_id"] == "sess-1"
        assert context["org_id"] == "org-1"

    @patch("rhesis.backend.jobs.architect.monitor._resume_architect")
    def test_end_to_end_race_condition(self, mock_resume, mock_redis):
        """Simulate the race: task finishes before registration.

        1. _on_task_done fires — no arch:task key → stores arch:early
        2. register_awaiting_tasks writes keys, then drains early → resume
        """
        pipe = mock_redis.pipeline.return_value

        # Phase 1: _on_task_done finds no registration
        mock_redis.exists.return_value = False
        _on_task_done(
            task_id="collect-xyz",
            state="SUCCESS",
            retval={
                "test_run_id": "tr-run-1",
                "execution_status": "Complete",
                "tests_passed": 8,
                "tests_failed": 2,
                "total_tests": 10,
                "test_set_name": "Safety Tests",
            },
        )

        # Verify early keys were stored
        early_set_calls = [
            c for c in pipe.method_calls if c[0] == "set" and "arch:early:" in str(c[1][0])
        ]
        assert len(early_set_calls) >= 1

        # Phase 2: register_awaiting_tasks
        # Reset mock to isolate phase 2
        mock_redis.reset_mock()
        pipe = mock_redis.pipeline.return_value

        # The early key exists when drain checks
        early_data = json.dumps(
            {
                "task_id": "collect-xyz",
                "state": "SUCCESS",
                "result": {
                    "test_run_id": "tr-run-1",
                    "execution_status": "Complete",
                    "tests_passed": 8,
                    "tests_failed": 2,
                },
            }
        )

        def _get_side_effect(key):
            if "arch:early:" in str(key):
                return early_data.encode()
            return None

        mock_redis.get.side_effect = _get_side_effect
        mock_redis.delete.return_value = 1  # claim succeeds
        mock_redis.decr.return_value = 0  # last task

        register_awaiting_tasks(
            session_id="sess-1",
            task_ids=["tr-run-1"],
            org_id="org-1",
            user_id="user-1",
            auto_approve=True,
            project_id="proj-1",
        )

        mock_resume.assert_called_once()
        ctx = mock_resume.call_args[0][1]
        assert ctx["auto_approve"] is True
        assert ctx["project_id"] == "proj-1"


# ---------------------------------------------------------------------------
# Waiting on the run rather than on the task that started it
# ---------------------------------------------------------------------------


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


_DISPATCH = {"task_id": "celery-exec", "test_run_id": "tr-1"}
_FINAL = {"test_run_id": "tr-1", "execution_status": "Complete", "tests_passed": 3}


class TestRepointToTestRun:
    def test_moves_the_wait_from_the_dispatch_task_to_the_run(self, mock_redis):
        context = json.dumps({"session_id": "sess-1"}).encode()
        waiting = {"arch:task:celery-exec": context}
        mock_redis.get.side_effect = waiting.get
        pipe = mock_redis.pipeline.return_value

        assert _repoint_to_test_run(mock_redis, "celery-exec", _DISPATCH) is True

        pipe.set.assert_called_once()
        assert pipe.set.call_args.args[0] == "arch:task:tr-1"
        pipe.delete.assert_called_once_with("arch:task:celery-exec")

    def test_leaves_a_finished_run_alone(self, mock_redis):
        mock_redis.get.return_value = json.dumps({"session_id": "sess-1"}).encode()
        assert _repoint_to_test_run(mock_redis, "celery-collect", _FINAL) is False
        mock_redis.pipeline.return_value.set.assert_not_called()

    def test_does_nothing_when_no_one_is_waiting(self, mock_redis):
        mock_redis.get.return_value = None
        assert _repoint_to_test_run(mock_redis, "celery-exec", _DISPATCH) is False

    def test_does_nothing_when_the_ids_are_the_same(self, mock_redis):
        assert _repoint_to_test_run(mock_redis, "tr-1", {"test_run_id": "tr-1"}) is False

    def test_skips_a_non_dict_result(self, mock_redis):
        assert _repoint_to_test_run(mock_redis, "celery-exec", "done") is False


class TestEffectiveIds:
    def test_a_registration_follows_the_note_left_for_it(self, mock_redis):
        mock_redis.get.return_value = b"tr-1"
        assert _effective_ids(mock_redis, ["celery-exec"]) == ["tr-1"]

    def test_an_id_with_no_note_is_used_as_written(self, mock_redis):
        mock_redis.get.return_value = None
        assert _effective_ids(mock_redis, ["celery-gen"]) == ["celery-gen"]


class TestWaitingOnATestRunEndToEnd:
    """The sequence that left a session waiting forever.

    execute_test_configuration only fans out the chord, so it finished six
    seconds after dispatch. That resumed the agent with no results, and the
    chord callback that carried the real ones then matched no registration.
    """

    @staticmethod
    def _redis():
        return _FakeRedis()

    @patch(_CHAT_TASK_PATH)
    def test_the_run_finishing_is_what_resumes_the_agent(self, mock_chat_task):
        r = self._redis()
        with patch("rhesis.backend.jobs.architect.monitor._get_redis", return_value=r):
            register_awaiting_tasks("sess-1", ["celery-exec"], "org-1", "user-1")

            # The dispatch task finishes first, carrying the run it started.
            _on_task_done(task_id="celery-exec", state="SUCCESS", retval=_DISPATCH)
            mock_chat_task.apply_async.assert_not_called()
            assert r.store.get("arch:task:tr-1") is not None

            # The chord callback carries the results that matter.
            _on_task_done(task_id="celery-collect", state="SUCCESS", retval=_FINAL)

        mock_chat_task.apply_async.assert_called_once()
        msg = mock_chat_task.apply_async.call_args.kwargs["kwargs"]["user_message"]
        assert "3 passed" in msg

    @patch(_CHAT_TASK_PATH)
    def test_a_registration_arriving_after_the_dispatch_still_waits(self, mock_chat_task):
        """The agent's turn can outlast the task it is about to wait on."""
        r = self._redis()
        with patch("rhesis.backend.jobs.architect.monitor._get_redis", return_value=r):
            _on_task_done(task_id="celery-exec", state="SUCCESS", retval=_DISPATCH)
            register_awaiting_tasks("sess-1", ["celery-exec"], "org-1", "user-1")
            mock_chat_task.apply_async.assert_not_called()

            _on_task_done(task_id="celery-collect", state="SUCCESS", retval=_FINAL)

        mock_chat_task.apply_async.assert_called_once()

    @patch(_CHAT_TASK_PATH)
    def test_a_run_that_finished_during_the_turn_resumes_at_once(self, mock_chat_task):
        r = self._redis()
        with patch("rhesis.backend.jobs.architect.monitor._get_redis", return_value=r):
            _on_task_done(task_id="celery-exec", state="SUCCESS", retval=_DISPATCH)
            _on_task_done(task_id="celery-collect", state="SUCCESS", retval=_FINAL)
            mock_chat_task.apply_async.assert_not_called()

            register_awaiting_tasks("sess-1", ["celery-exec"], "org-1", "user-1")

        mock_chat_task.apply_async.assert_called_once()
        msg = mock_chat_task.apply_async.call_args.kwargs["kwargs"]["user_message"]
        assert "3 passed" in msg
