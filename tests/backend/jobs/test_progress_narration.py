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
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.execution.batch.evaluation import score
from rhesis.backend.jobs.execution.batch.invocation import TestOutput
from rhesis.backend.jobs.execution.batch.runner import run_batch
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
                "rhesis.backend.jobs.test_set._save_test_set_to_database",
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
            "Generating 5 single turn tests using fake-model",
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
@pytest.mark.parametrize("metered, shown", [(False, "gpt-4o"), (True, "Rhesis")])
def test_generation_names_only_the_organization_s_own_model(metered, shown):
    from rhesis.backend.jobs.test_set import _shown

    assert _shown(MagicMock(model_name="gpt-4o", usage_metered=metered)) == shown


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
                "rhesis.backend.jobs.test_set._save_test_set_to_database",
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
            updated=4,
            removed=2,
            unchanged=3,
            new_garak_version="0.18.0",
            old_garak_version="0.14.0",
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
            "Sync complete: 1 added, 4 updated, 2 removed, 3 unchanged",
        ]


def _batch_ctx(categories, **values):
    """A run's context, with one test per category: t1, t2, ..."""
    return ExecutionContext(
        test_config=MagicMock(),
        test_run=MagicMock(attributes={}),
        test_set=MagicMock(),
        endpoint=MagicMock(),
        organization_id="org-1",
        user_id="user-1",
        recovery_rounds=0,
        test_data={
            f"t{i}": {
                "test": MagicMock(category=name and SimpleNamespace(name=name)),
                "prompt_content": "prompt",
                "expected_response": "",
            }
            for i, name in enumerate(categories, 1)
        },
        **values,
    )


@pytest.mark.unit
class TestMetricLevelNarration:
    """Metrics aren't narrated one by one: that made ~28,000 activity rows for one large run."""

    @staticmethod
    def _score(evaluate, emitted):
        ctx = _batch_ctx([None], metric_configs=[MagicMock(class_name="Judge")])
        test = MagicMock(test_configuration={}, test_metadata={})
        return asyncio.run(
            score(
                ctx,
                MagicMock(a_evaluate=evaluate),
                test,
                "t1",
                TestOutput(response={"output": "hello"}),
                "prompt",
                "expected",
                on_emit=emitted.append,
            )
        )

    def test_a_scored_metric_is_not_narrated(self):
        emitted = []
        evaluate = AsyncMock(return_value={"Toxicity": {}})

        assert self._score(evaluate, emitted) == {"Toxicity": {}}
        assert evaluate.call_args.kwargs.get("on_metric_complete") is None
        assert emitted == []

    def test_a_failed_evaluation_is(self):
        emitted = []

        assert self._score(AsyncMock(side_effect=RuntimeError("no judge")), emitted) == {}
        assert emitted == ["  Metric evaluation failed: no judge"]


@pytest.mark.unit
class TestBatchExecutionNarration:
    """Each finished test is narrated. Its progress is written with its result instead
    (see test_batch_progress_in_persist.py).
    """

    @staticmethod
    def _run(ctx, result):
        emitted = []

        async def _finished(ctx, test_id, *args, **kwargs):
            return {"test_id": test_id, "execution_time": 10, **result}

        with patch(
            "rhesis.backend.jobs.execution.batch.runner._execute_single_test",
            side_effect=_finished,
        ):
            asyncio.run(run_batch(ctx, list(ctx.test_data), on_emit=emitted.append))
        return emitted

    # One endpoint slot is a sequential run.
    @pytest.mark.parametrize("concurrency", [4, 1])
    def test_reports_per_test_narration(self, concurrency):
        ctx = _batch_ctx(["Prompt Injection", "Data Leakage"], batch_concurrency=concurrency)

        emitted = self._run(ctx, {"status": "succeeded"})

        assert emitted == [
            "Test 1/2 succeeded — Prompt Injection",
            "Test 2/2 succeeded — Data Leakage",
        ]

    @pytest.mark.parametrize(
        "status, wording", [("failed", "failed"), ("endpoint_error", "endpoint error")]
    )
    def test_reports_the_reason_of_a_failure(self, status, wording):
        emitted = self._run(_batch_ctx([None]), {"status": status, "error": "boom"})

        assert emitted == [f"Test 1/1 {wording}: boom"]
