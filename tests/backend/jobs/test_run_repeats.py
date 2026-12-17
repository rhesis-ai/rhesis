"""Repeats inside one run: every test once, then again, each result tagged with its repeat."""

import asyncio
from types import SimpleNamespace

from rhesis.backend.app.services.telemetry.linking_service import _repeat_of
from rhesis.backend.jobs.execution import batch as batch_module


def test_batch_runs_repeat_by_repeat_with_each_repeats_existing_results(monkeypatch):
    seen = []

    async def run_batch(ctx, test_ids, on_emit=None, on_test_phase=None):
        seen.append((ctx.repeat_index, set(ctx.existing_result_ids), set(ctx.test_data)))
        ctx.test_data.clear()  # as finished tests drop their data
        return [{"test_id": tid, "status": "succeeded"} for tid in test_ids]

    persisted = []
    monkeypatch.setattr(batch_module, "run_batch", run_batch)
    monkeypatch.setattr(batch_module, "run_on_thread_loop", asyncio.run)
    monkeypatch.setattr(
        batch_module, "_persist_failed_results", lambda ctx, r: persisted.append(ctx.repeat_index)
    )
    monkeypatch.setattr(batch_module, "is_task_revoked", lambda task_id: False)
    ctx = SimpleNamespace(
        repeat_index=0,
        existing_result_ids=set(),
        existing_by_repeat={1: {"t1"}},
        test_data={"t1": {}, "t2": {}},
        input_files={},
        deadline_exceeded=False,
        celery_task_id=None,
    )

    results = batch_module._run_repeats(ctx, ["t1", "t2"], 3, None, None)

    every = {"t1", "t2"}
    assert seen == [(0, set(), every), (1, {"t1"}, every), (2, set(), every)]
    assert persisted == [0, 1, 2]
    assert [(r["test_id"], r["repeat_index"]) for r in results] == [
        ("t1", 0),
        ("t2", 0),
        ("t1", 1),
        ("t2", 1),
        ("t1", 2),
        ("t2", 2),
    ]


def test_batch_stops_between_repeats_when_cancelled(monkeypatch):
    async def run_batch(ctx, test_ids, on_emit=None, on_test_phase=None):
        return [{"test_id": tid, "status": "succeeded"} for tid in test_ids]

    monkeypatch.setattr(batch_module, "run_batch", run_batch)
    monkeypatch.setattr(batch_module, "run_on_thread_loop", asyncio.run)
    monkeypatch.setattr(batch_module, "_persist_failed_results", lambda ctx, r: None)
    monkeypatch.setattr(batch_module, "is_task_revoked", lambda task_id: True)
    ctx = SimpleNamespace(
        repeat_index=0,
        existing_result_ids=set(),
        existing_by_repeat={},
        test_data={},
        input_files={},
        deadline_exceeded=False,
        celery_task_id="task",
    )

    assert len(batch_module._run_repeats(ctx, ["t1"], 3, None, None)) == 1


def test_a_span_names_its_repeat_and_repeat_zero_may_not():
    assert _repeat_of(SimpleNamespace(attributes={"rhesis.test.repeat": 2})) == 2
    assert _repeat_of(SimpleNamespace(attributes={})) == 0
    assert _repeat_of(SimpleNamespace(attributes={"rhesis.test.repeat": "x"})) == 0


def test_sequential_plays_every_test_then_again_from_the_run_config():
    from rhesis.backend.jobs.execution.sequential import _run_items

    run = SimpleNamespace(run_config={"repeats": 2})
    tests = [SimpleNamespace(id="a"), SimpleNamespace(id="b")]
    items = [(test.id, repeat) for test, repeat in _run_items(run, tests)]
    assert items == [("a", 0), ("b", 0), ("a", 1), ("b", 1)]


def test_repeats_come_from_the_run_config_within_the_limit():
    from rhesis.backend.app.constants import MAX_RUN_REPEATS
    from rhesis.backend.app.services.test_set import run_repeats

    assert run_repeats(None) == 1
    assert run_repeats({"repeats": True}) == 1
    assert run_repeats({"repeats": 3}) == 3
    assert run_repeats({"repeats": MAX_RUN_REPEATS + 5}) == MAX_RUN_REPEATS
