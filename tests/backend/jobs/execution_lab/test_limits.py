"""How many tests are in each step at once, and what a stopped run leaves behind."""

import asyncio
import threading
import time
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from celery.worker.control import Panel

from rhesis.backend.app import models
from rhesis.backend.app.services.test_execution import execute_test_in_place
from rhesis.backend.app.usage_attribution import current_usage_org, usage_attribution
from rhesis.backend.jobs.execution.batch.invocation import _resolve_contract, prepare_test
from rhesis.backend.jobs.execution.batch.runner import run_batch
from rhesis.backend.jobs.execution.shared import RUN_TIME_LIMIT_ERROR
from tests.backend.jobs.execution_lab.lab import Lab

BATCH = "rhesis.backend.jobs.execution.batch"
MODES = ["Parallel", "Sequential"]


@pytest.fixture
def judged(lab: Lab) -> str:
    return lab.add_requirement("judged", [lab.add_metric("Quality")])


def test_a_sequential_run_scores_while_the_next_test_runs(lab: Lab, judged: str):
    lab.endpoint.seconds, lab.model.seconds = 0.1, 0.6
    tests = [lab.add_test(f"hello {i}", judged) for i in range(12)]
    run = lab.add_run(tests, execution_mode="Sequential", batch_concurrency=8)
    lab.execute(run)

    assert lab.endpoint.peak == 1
    assert lab.model.peak == 5
    times = [row["time"] for rows in lab.results(run).values() for row in rows]
    assert len(times) == 12
    # The endpoint's 100 ms, without the judge's 600.
    assert max(times) < 600


def test_a_sequential_run_keeps_the_order_of_its_tests(lab: Lab, judged: str):
    """A conversation is prepared first, and the slowest one to prepare leads here."""
    tests = [lab.add_test(f"test {i}", judged, multi_turn=i % 2 == 0) for i in range(6)]
    run = lab.add_run(tests, execution_mode="Sequential")
    order, waits = [], {}

    async def in_order(ctx, test_ids, *args, **kwargs):
        order.extend(test_ids)
        waits.update({test_id: 0.3 - i * 0.05 for i, test_id in enumerate(test_ids)})
        return await run_batch(ctx, test_ids, *args, **kwargs)

    async def uneven(ctx, test, test_id):
        await asyncio.sleep(waits[test_id])
        await prepare_test(ctx, test, test_id)

    with patch(f"{BATCH}.runner.prepare_test", uneven), patch(f"{BATCH}.run_batch", in_order):
        lab.execute(run)
    generating = [test for test, phase in lab.phases if phase == "generating"]
    assert len(order) == 6 and generating == order


@pytest.mark.parametrize("mode", MODES)
def test_interpreting_leaves_the_default_threads_free(lab: Lab, judged: str, mode: str):
    """Endpoint calls look up their host there, and must not wait for a model."""
    threads, billed = [], []

    def watched(ctx, test_id):
        threads.append(threading.current_thread().name)
        billed.append(current_usage_org())
        return _resolve_contract(ctx, test_id)

    run = lab.add_run([lab.add_test("book a room", judged, True)], execution_mode=mode)
    with (
        patch(f"{BATCH}.invocation._resolve_contract", watched),
        usage_attribution(lab.org_id),
    ):
        lab.execute(run)
    assert [name.startswith("test-preparation") for name in threads] == [True]
    assert billed == [lab.org_id]


def test_a_parallel_run_keeps_its_endpoint_busy_while_judges_work(lab: Lab, judged: str):
    lab.endpoint.seconds, lab.model.seconds = 0.2, 0.2
    tests = [lab.add_test(f"hello {i}", judged) for i in range(24)]
    lab.execute(lab.add_run(tests, batch_concurrency=6))
    assert lab.endpoint.peak == 6
    assert lab.model.peak == 6


def test_the_endpoint_waits_when_judges_fall_behind(lab: Lab, judged: str):
    """At most twice the scoring limit is held unsaved, so a stopped run loses few answers."""
    lab.model.seconds = 30
    tests = [lab.add_test(f"hello {i}", judged) for i in range(20)]
    run = lab.add_run(tests, batch_concurrency=2)
    with patch("rhesis.backend.jobs.execution.batch.run_deadline", lambda: time.monotonic() + 1.5):
        lab.execute(run)
    # 5 being scored, 5 waiting for a judge, and 2 holding the endpoint's slots.
    assert len(lab.endpoint.calls) == 12


@pytest.mark.parametrize("mode", MODES)
def test_a_time_limit_while_waiting_for_a_judge(lab: Lab, judged: str, mode: str):
    lab.model.seconds = 30
    tests = [lab.add_test(f"hello {i}", judged) for i in range(7)]
    run = lab.add_run(tests, execution_mode=mode)
    with patch("rhesis.backend.jobs.execution.batch.run_deadline", lambda: time.monotonic() + 1.5):
        lab.execute(run)
    rows = lab.results(run)
    assert [len(rows[test]) for test in tests] == [1] * 7
    assert {row["output"]["message"] for r in rows.values() for row in r} == {RUN_TIME_LIMIT_ERROR}


@pytest.mark.parametrize("mode", MODES)
def test_a_cancel_while_waiting_for_a_judge(lab: Lab, judged: str, mode: str):
    """What was saved stays; the rest is dropped without a row."""
    fast = lab.add_requirement("unjudged", [])
    saved = lab.add_test("nothing to judge", fast)
    lab.model.seconds = 30
    waiting = [lab.add_test(f"hello {i}", judged) for i in range(4)]
    run = lab.add_run([saved, *waiting], execution_mode=mode)
    with lab.db() as db:
        task_id = db.get(models.TestRun, uuid.UUID(run)).attributes["task_id"]
    cancel = threading.Timer(1.5, Panel.data["revoke"], [SimpleNamespace(), task_id])
    cancel.start()
    result = lab.execute(run)
    assert result["status"] == "cancelled"
    assert {test: len(rows) for test, rows in lab.results(run).items()} == {saved: 1}


@pytest.mark.parametrize("mode", MODES)
def test_a_slow_test_is_stopped_at_its_own_limit(lab: Lab, judged: str, mode: str):
    slow, quick = lab.add_test("slow words", judged), lab.add_test("hello", judged)
    run = lab.add_run([slow, quick], execution_mode=mode, per_test_timeout=1)
    lab.execute(run)
    rows = lab.results(run)
    assert rows[slow][0]["output"]["message"].startswith("Per-test time limit reached (1s)")
    assert rows[quick][0]["verdict"] == "pass"


def test_a_trial_holds_no_connection_while_it_waits(lab: Lab, judged: str):
    test = lab.add_test("hello", judged)
    held = []
    with lab.outside_world(), lab.db() as db:
        answer = lab.endpoint._answer
        with patch.object(
            lab.endpoint,
            "_answer",
            lambda body: (held.append(db.in_transaction()), answer(body))[1],
        ):
            asyncio.run(
                execute_test_in_place(
                    db=db,
                    request_data={"test_id": test},
                    endpoint_id=lab.endpoint_id,
                    organization_id=lab.org_id,
                    user_id=lab.user_id,
                )
            )
    assert held == [False]


def test_a_trial_leaves_the_event_loop_free(lab: Lab, judged: str):
    """Other requests of the server process keep running through the endpoint call, the
    database work and the judges."""
    lab.endpoint.seconds, lab.model.seconds = 0.3, 0.3
    test = lab.add_test("book a room", judged, True)
    lab.try_out(test_id=test)  # imports and caches, which a server has warm

    async def longest_pause() -> float:
        longest, last, running = 0.0, time.monotonic(), True

        async def beat():
            nonlocal longest, last
            while running:
                await asyncio.sleep(0.01)
                now = time.monotonic()
                longest, last = max(longest, now - last), now

        beating = asyncio.create_task(beat())
        await execute_test_in_place(
            db=db,
            request_data={"test_id": test},
            endpoint_id=lab.endpoint_id,
            organization_id=lab.org_id,
            user_id=lab.user_id,
        )
        running = False
        await beating
        return longest

    with lab.outside_world(), lab.db() as db:
        assert asyncio.run(longest_pause()) < 0.3
