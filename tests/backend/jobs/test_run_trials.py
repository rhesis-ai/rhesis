"""Trials inside one run: every test once, then again, each result tagged with its trial."""

import asyncio
from types import SimpleNamespace

from rhesis.backend.app.services.telemetry.linking_service import _trial_of
from rhesis.backend.jobs.execution import batch as batch_module


def test_batch_runs_trial_by_trial_with_each_trials_existing_results(monkeypatch):
    seen = []

    async def run_batch(ctx, test_ids, on_emit=None, on_test_phase=None):
        seen.append((ctx.trial_index, set(ctx.existing_result_ids), set(ctx.test_data)))
        ctx.test_data.clear()  # as finished tests drop their data
        return [{"test_id": tid, "status": "succeeded"} for tid in test_ids]

    persisted = []
    monkeypatch.setattr(batch_module, "run_batch", run_batch)
    monkeypatch.setattr(batch_module, "run_on_thread_loop", asyncio.run)
    monkeypatch.setattr(
        batch_module, "_persist_failed_results", lambda ctx, r: persisted.append(ctx.trial_index)
    )
    monkeypatch.setattr(batch_module, "is_task_revoked", lambda task_id: False)
    ctx = SimpleNamespace(
        trial_index=0,
        existing_result_ids=set(),
        existing_by_trial={1: {"t1"}},
        test_data={"t1": {}, "t2": {}},
        input_files={},
        unsaved_traces={},
        deadline_exceeded=False,
        celery_task_id=None,
    )

    results = batch_module._run_trials(ctx, ["t1", "t2"], 3, None, None)

    every = {"t1", "t2"}
    assert seen == [(0, set(), every), (1, {"t1"}, every), (2, set(), every)]
    assert persisted == [0, 1, 2]
    assert [(r["test_id"], r["trial_index"]) for r in results] == [
        ("t1", 0),
        ("t2", 0),
        ("t1", 1),
        ("t2", 1),
        ("t1", 2),
        ("t2", 2),
    ]


def test_batch_stops_between_trials_when_cancelled(monkeypatch):
    async def run_batch(ctx, test_ids, on_emit=None, on_test_phase=None):
        return [{"test_id": tid, "status": "succeeded"} for tid in test_ids]

    monkeypatch.setattr(batch_module, "run_batch", run_batch)
    monkeypatch.setattr(batch_module, "run_on_thread_loop", asyncio.run)
    monkeypatch.setattr(batch_module, "_persist_failed_results", lambda ctx, r: None)
    monkeypatch.setattr(batch_module, "is_task_revoked", lambda task_id: True)
    ctx = SimpleNamespace(
        trial_index=0,
        existing_result_ids=set(),
        existing_by_trial={},
        test_data={},
        input_files={},
        unsaved_traces={},
        deadline_exceeded=False,
        celery_task_id="task",
    )

    assert len(batch_module._run_trials(ctx, ["t1"], 3, None, None)) == 1


def test_a_span_names_its_trial_and_trial_zero_may_not():
    assert _trial_of(SimpleNamespace(attributes={"rhesis.test.trial": 2})) == 2
    assert _trial_of(SimpleNamespace(attributes={})) == 0
    # An agent on SDK 0.24.0 writes the old name.
    assert _trial_of(SimpleNamespace(attributes={"rhesis.test.repeat": 2})) == 2
    assert _trial_of(SimpleNamespace(attributes={"rhesis.test.trial": "x"})) == 0
