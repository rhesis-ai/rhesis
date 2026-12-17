"""Progress narration: each flow's new ``self.emit(...)`` calls fire with the
expected message at the expected checkpoint.

``BaseJob.emit`` itself is already covered exhaustively (test_base_job_emit.py,
test_dispatcher.py, test_websocket_sink.py) -- these tests only pin down that
each task calls it, with the right count and message, at the right moment.
Mocking follows each module's own existing test harness
(test_owasp_test_set_task.py, test_garak.py) rather than inventing a new one.
"""

import asyncio
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.jobs.garak import import_garak_probes_task, sync_garak_test_set_task
from rhesis.backend.jobs.test_set import (
    generate_and_save_owasp_test_set,
    generate_and_save_test_set,
)


@contextmanager
def _fake_db_session(db):
    yield db


def _fake_db_test_set():
    row = MagicMock()
    row.id = "ts-1"
    row.name = "Test Set"
    row.description = "desc"
    row.short_description = "short"
    row.attributes = {"metadata": {}}
    return row


@pytest.mark.unit
class TestTestSetGenerationNarration:
    def test_emits_generating_generated_and_saved_in_order(self):
        fake_sdk_test_set = MagicMock()
        fake_sdk_test_set.tests = [MagicMock() for _ in range(5)]
        mock_synthesizer = MagicMock()

        def _fake_generate(num_tests, on_progress=None):
            if on_progress:
                on_progress(3, 5)
                on_progress(5, 5)
            return fake_sdk_test_set

        mock_synthesizer.generate.side_effect = _fake_generate

        with (
            patch.object(
                generate_and_save_test_set,
                "get_tenant_context",
                return_value=("org-1", "user-1", "proj-1"),
            ),
            patch.object(generate_and_save_test_set, "update_state"),
            patch.object(generate_and_save_test_set, "emit") as mock_emit,
            patch.object(generate_and_save_test_set, "set_progress") as mock_progress,
            patch(
                "rhesis.backend.jobs.test_set._resolve_generation_model",
                return_value="fake-model",
            ),
            patch(
                "rhesis.sdk.synthesizers.ConfigSynthesizer",
                return_value=mock_synthesizer,
            ),
            patch(
                "rhesis.backend.jobs.test_set._save_to_new_test_set",
                return_value=_fake_db_test_set(),
            ),
            patch("rhesis.backend.app.services.usage.dispatch_accrual"),
        ):
            generate_and_save_test_set(
                config={"requirements": ["req1"]},
                num_tests=5,
            )

        messages = [call.args[0] for call in mock_emit.call_args_list]
        assert messages == [
            "Generating 5 questions using fake-model",
            "Generated 3 of 5 tests",
            "Generated 5 of 5 tests",
            "Saved 5 tests to test set",
        ]
        assert mock_progress.call_args_list == [
            ((0, 5),),
            ((3, 5),),
            ((5, 5),),
            ((5, 5),),
        ]


@pytest.mark.unit
class TestOwaspTestSetGenerationNarration:
    def test_emits_generating_generated_and_saved_in_order(self):
        fake_sdk_test_set = MagicMock()
        fake_sdk_test_set.tests = [MagicMock() for _ in range(3)]
        mock_synthesizer = MagicMock()

        def _fake_generate(num_tests, on_progress=None):
            if on_progress:
                on_progress(3, 3)
            return fake_sdk_test_set

        mock_synthesizer.generate.side_effect = _fake_generate

        with (
            patch.object(
                generate_and_save_owasp_test_set,
                "get_tenant_context",
                return_value=("org-1", "user-1", "proj-1"),
            ),
            patch.object(generate_and_save_owasp_test_set, "update_state"),
            patch.object(generate_and_save_owasp_test_set, "emit") as mock_emit,
            patch.object(generate_and_save_owasp_test_set, "set_progress") as mock_progress,
            patch(
                "rhesis.backend.jobs.test_set._resolve_generation_model",
                return_value="fake-model",
            ),
            patch(
                "rhesis.sdk.synthesizers.OWASPSynthesizer",
                return_value=mock_synthesizer,
            ),
            patch(
                "rhesis.backend.jobs.test_set._save_to_new_test_set",
                return_value=_fake_db_test_set(),
            ),
            patch("rhesis.backend.app.services.usage.dispatch_accrual"),
        ):
            generate_and_save_owasp_test_set(
                framework="llm",
                purpose="customer service chatbot for a bank",
                categories=["llm01"],
                num_tests=3,
            )

        messages = [call.args[0] for call in mock_emit.call_args_list]
        assert messages == [
            "Generating 3 OWASP LLM tests using fake-model",
            "Generated 3 of 3 tests",
            "Saved 3 tests to test set",
        ]
        assert mock_progress.call_args_list == [
            ((0, 3),),
            ((3, 3),),
            ((3, 3),),
        ]


@pytest.mark.unit
class TestGarakImportNarration:
    def test_emits_importing_and_complete_counts(self):
        mock_db = MagicMock()
        mock_importer = MagicMock()
        mock_importer.import_probes.return_value = {
            "test_sets": [],
            "total_test_sets": 2,
            "total_tests": 42,
            "garak_version": "0.14.0",
        }

        with (
            patch.object(
                import_garak_probes_task,
                "get_tenant_context",
                return_value=("org-1", "user", None),
            ),
            patch.object(
                import_garak_probes_task, "get_db_session", return_value=_fake_db_session(mock_db)
            ),
            patch.object(import_garak_probes_task, "emit") as mock_emit,
            patch(
                "rhesis.backend.app.services.garak.importer.GarakImporter",
                return_value=mock_importer,
            ),
            patch("rhesis.backend.app.services.usage.dispatch_accrual"),
        ):
            import_garak_probes_task(
                probes=[
                    {"module_name": "dan", "class_name": "Dan_11_0", "custom_name": None},
                    {"module_name": "dan", "class_name": "Dan_10_0", "custom_name": None},
                ],
                name_prefix="Garak",
                description_template=None,
            )

        messages = [call.args[0] for call in mock_emit.call_args_list]
        assert messages == [
            "Importing 2 Garak probe(s)",
            "Garak import complete: 2 test sets, 42 tests",
        ]


@pytest.mark.unit
class TestGarakSyncNarration:
    def test_emits_syncing_and_complete_counts(self):
        from rhesis.backend.app.services.garak.sync import SyncResult

        mock_db = MagicMock()
        mock_sync_service = MagicMock()
        mock_sync_service.sync_test_set.return_value = SyncResult(
            added=1,
            removed=2,
            unchanged=3,
            new_garak_version="0.14.0",
            old_garak_version="0.13.0",
        )

        with (
            patch.object(
                sync_garak_test_set_task, "get_tenant_context", return_value=("org", "user", None)
            ),
            patch.object(
                sync_garak_test_set_task, "get_db_session", return_value=_fake_db_session(mock_db)
            ),
            patch.object(sync_garak_test_set_task, "emit") as mock_emit,
            patch(
                "rhesis.backend.app.services.garak.sync.GarakSyncService",
                return_value=mock_sync_service,
            ),
            patch("rhesis.backend.app.services.usage.dispatch_accrual"),
        ):
            sync_garak_test_set_task(test_set_id="test-set-id")

        messages = [call.args[0] for call in mock_emit.call_args_list]
        assert messages == [
            "Syncing Garak test set",
            "Sync complete: 1 added, 2 removed, 3 unchanged",
        ]


@pytest.mark.unit
class TestMetricLevelNarration:
    """judge does not wire on_emit into per-metric feedback.

    Per-metric narration was producing ~28,000 ActivityLogged events (each
    opening its own DB session) for a single large run. The loop's "Test N/M"
    line is the only narration left.
    """

    def _evaluate(self, returns, **kwargs):
        from tests.backend.fixtures.engine import judge_output

        ctx = MagicMock()
        ctx.get_metric_configs_for_test.return_value = ["cfg"]
        with patch(
            "rhesis.backend.jobs.execution.engine.play.a_evaluate_test",
            AsyncMock(return_value=returns),
        ):
            result = asyncio.run(
                judge_output(ctx, MagicMock(), MagicMock(), "t1", {"response": "hello"}, **kwargs)
            )
        return result

    def test_no_emit_without_callback(self):
        assert self._evaluate({}) == {}

    def test_on_emit_present_still_gets_no_per_metric_callback(self):
        """Passing on_emit no longer wires it into a per-metric callback."""
        emit_calls = []

        result = self._evaluate({"Toxicity": {}}, on_emit=emit_calls.append)

        assert result == {"Toxicity": {}}
        assert emit_calls == []


@pytest.mark.unit
class TestRunNarration:
    """The loop calls on_emit after each play completes, in either execution mode.

    No on_progress here: progress is written inside persist_result's
    transaction (see test_progress_in_persist.py), not via a callback.
    """

    def test_reports_per_test_narration(self):
        from rhesis.backend.jobs.execution.engine.loop import run_loop
        from rhesis.backend.jobs.execution.engine.play import Play

        ctx = MagicMock()
        ctx.batch_concurrency = 4
        ctx.per_test_timeout = 60
        ctx.recovery_rounds = 0
        ctx.celery_task_id = None
        ctx.deadline = None
        ctx.has_metrics = False

        topic1 = MagicMock()
        topic1.name = "Harmful/Prompt Injection"
        test1 = MagicMock(simulate=False)
        test1.topic = topic1
        topic2 = MagicMock()
        topic2.name = "Harmful/Data Leakage"
        test2 = MagicMock(simulate=False)
        test2.topic = topic2
        ctx.test_data = {
            "t1": {"test": test1},
            "t2": {"test": test2},
        }

        emit_calls = []

        async def _fake_single(ctx, play, agent, evaluator, on_emit=None, on_test_phase=None):
            return {"test_id": play.test_id, "status": "succeeded", "execution_time": 10}

        with patch(
            "rhesis.backend.jobs.execution.engine.loop.run_play",
            side_effect=_fake_single,
        ):
            results = asyncio.run(
                run_loop(
                    ctx,
                    [Play("t1"), Play("t2")],
                    on_emit=lambda m: emit_calls.append(m),
                )
            )

        assert len(results) == 2
        assert emit_calls[0].startswith("Test 1/2 succeeded")
        assert emit_calls[1].startswith("Test 2/2 succeeded")
        assert any("Prompt Injection" in m or "Data Leakage" in m for m in emit_calls)

    def test_reports_error_reason_on_failure(self):
        from rhesis.backend.jobs.execution.engine.loop import run_loop
        from rhesis.backend.jobs.execution.engine.play import Play

        ctx = MagicMock()
        ctx.batch_concurrency = 4
        ctx.per_test_timeout = 60
        ctx.recovery_rounds = 0
        ctx.celery_task_id = None
        ctx.deadline = None
        ctx.has_metrics = False

        test1 = MagicMock(simulate=False)
        test1.topic = None
        ctx.test_data = {"t1": {"test": test1}}

        emit_calls = []

        async def _fake_single(ctx, play, agent, evaluator, on_emit=None, on_test_phase=None):
            return {
                "test_id": play.test_id,
                "status": "failed",
                "error": "Timeout after 60s",
                "execution_time": 60000,
            }

        with patch(
            "rhesis.backend.jobs.execution.engine.loop.run_play",
            side_effect=_fake_single,
        ):
            asyncio.run(
                run_loop(
                    ctx,
                    [Play("t1")],
                    on_emit=lambda m: emit_calls.append(m),
                )
            )

        assert len(emit_calls) == 1
        assert "failed" in emit_calls[0]
        assert "Timeout after 60s" in emit_calls[0]
