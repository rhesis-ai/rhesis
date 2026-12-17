"""One engine for every run: plays under a concurrency limit, sequential being a limit of 1.

Real ``run_loop`` and ``run_play``; only the conversation, the judge and the writer are
stubbed, so these pin what the loop itself decides.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.enums import ExecutionMode
from rhesis.backend.jobs.execution.engine import plays_of
from rhesis.backend.jobs.execution.engine.context import ExecutionContext, execution_mode
from rhesis.backend.jobs.execution.engine.loop import run_loop
from rhesis.backend.jobs.execution.engine.play import Play
from tests.backend.fixtures.engine import ran

PLAY = "rhesis.backend.jobs.execution.engine.play"
TESTS = [SimpleNamespace(id=f"t{i}") for i in range(5)]


class _Writer:
    """Stands in for ResultWriter: keeps what each play wrote."""

    saved: list = []

    def __init__(self, ctx):
        pass

    async def save(self, play, test, output, metrics, deferred_traces):
        _Writer.saved.append((play.key, output, metrics))

    async def close(self):
        pass


def _ctx(concurrency, tests=TESTS, **overrides) -> ExecutionContext:
    test_run = MagicMock(id="run-1", run_config={})
    endpoint = MagicMock(project_id=None, environment=None)
    ctx = ExecutionContext(
        test_run=test_run,
        test_set=MagicMock(),
        endpoint=endpoint,
        organization_id="org-1",
        user_id="user-1",
        test_data={t.id: {"test": MagicMock(simulate=False, topic=None)} for t in tests},
        batch_concurrency=concurrency,
        per_test_timeout=30,
        recovery_rounds=0,
    )
    for key, value in overrides.items():
        setattr(ctx, key, value)
    return ctx


class _Endpoint:
    """Answers each play after a delay that differs per test, counting calls in flight."""

    def __init__(self, fail_first=()):
        self.in_flight = 0
        self.most_in_flight = 0
        self.started = []
        self._fail_first = set(fail_first)

    async def __call__(self, ctx, play, test, penelope_agent=None):
        self.started.append(play.key)
        self.in_flight += 1
        self.most_in_flight = max(self.most_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0.001 * (5 - int(play.test_id[1:])))
            if play.key in self._fail_first:
                self._fail_first.discard(play.key)
                raise RuntimeError("connection reset")
            return ran({"output": f"reply {play.test_id}/{play.repeat_index}"})
        finally:
            self.in_flight -= 1


async def _judge(ctx, evaluator, test, test_id, run, on_emit=None):
    return {"m": {"is_successful": True, "reason": run.conversation.output["output"]}}


async def _run(ctx, plays, endpoint=None):
    _Writer.saved = []
    endpoint = endpoint or _Endpoint()
    with (
        patch(f"{PLAY}.converse", new=endpoint),
        patch(f"{PLAY}.judge", new=_judge),
        patch("rhesis.backend.jobs.execution.engine.writer.ResultWriter", _Writer),
    ):
        results = await run_loop(ctx, plays)
    return results, endpoint, sorted(_Writer.saved)


@pytest.mark.asyncio
class TestSequentialIsALimitOfOne:
    async def test_sequential_and_parallel_write_the_same_results(self):
        plays = plays_of(TESTS, 2)

        sequential, one_at_a_time, seq_rows = await _run(_ctx(1), plays)
        parallel, all_at_once, par_rows = await _run(_ctx(8), plays)

        assert seq_rows == par_rows
        assert len(seq_rows) == 10
        strip = [{k: v for k, v in r.items() if k != "execution_time"} for r in sequential]
        assert strip == [{k: v for k, v in r.items() if k != "execution_time"} for r in parallel]
        assert one_at_a_time.most_in_flight == 1
        assert all_at_once.most_in_flight > 1

    async def test_sequential_plays_in_list_order(self):
        plays = plays_of(TESTS, 2)

        _, endpoint, _ = await _run(_ctx(1), plays)

        assert endpoint.started == [play.key for play in plays]

    def test_the_execution_mode_setting_reads_safely(self):
        def run(config):
            return SimpleNamespace(id="run-1", run_config=config)

        assert execution_mode(run({"execution_mode": "Sequential"})) is ExecutionMode.SEQUENTIAL
        assert execution_mode(run({"execution_mode": "Parallel"})) is ExecutionMode.PARALLEL
        assert execution_mode(run({})) is ExecutionMode.PARALLEL
        assert execution_mode(run({"execution_mode": "Batch"})) is ExecutionMode.PARALLEL
        assert execution_mode(run(None)) is ExecutionMode.PARALLEL


@pytest.mark.asyncio
class TestRepeats:
    async def test_every_repeat_writes_its_own_row(self):
        tests = TESTS[:2]

        results, _, rows = await _run(_ctx(4, tests), plays_of(tests, 3))

        assert [(r["test_id"], r["repeat_index"]) for r in results] == [
            ("t0", 0),
            ("t1", 0),
            ("t0", 1),
            ("t1", 1),
            ("t0", 2),
            ("t1", 2),
        ]
        assert [key for key, _, _ in rows] == sorted((t, r) for t in ("t0", "t1") for r in range(3))
        assert {output["output"] for _, output, _ in rows} == {
            f"reply {t}/{r}" for t in ("t0", "t1") for r in range(3)
        }

    async def test_input_files_stay_until_a_tests_last_repeat(self):
        tests = TESTS[:1]
        ctx = _ctx(1, tests, input_files={"t0": ["file"]})
        seen = []
        endpoint = _Endpoint()

        async def _converse(ctx, play, test, penelope_agent=None):
            seen.append("t0" in ctx.input_files)
            return await endpoint(ctx, play, test)

        with (
            patch(f"{PLAY}.converse", new=_converse),
            patch(f"{PLAY}.judge", new=_judge),
            patch("rhesis.backend.jobs.execution.engine.writer.ResultWriter", _Writer),
        ):
            await run_loop(ctx, plays_of(tests, 3))

        assert seen == [True, True, True]
        assert "t0" not in ctx.input_files


@pytest.mark.asyncio
class TestJobRetry:
    async def test_plays_with_a_result_are_not_run_again(self):
        """A retried job reads the rows already written and plays only the rest."""
        tests = TESTS[:2]
        ctx = _ctx(4, tests, existing={("t0", 0), ("t1", 1)})

        results, endpoint, rows = await _run(ctx, plays_of(tests, 2))

        assert sorted(endpoint.started) == [("t0", 1), ("t1", 0)]
        assert [key for key, _, _ in rows] == [("t0", 1), ("t1", 0)]
        statuses = {(r["test_id"], r["repeat_index"]): r["status"] for r in results}
        assert statuses == {
            ("t0", 0): "skipped",
            ("t1", 0): "succeeded",
            ("t0", 1): "succeeded",
            ("t1", 1): "skipped",
        }

    async def test_a_recovery_pass_retries_only_the_failed_play(self):
        ctx = _ctx(4, TESTS[:2], recovery_rounds=1)
        endpoint = _Endpoint(fail_first={("t1", 0)})

        results, endpoint, rows = await _run(ctx, plays_of(TESTS[:2], 1), endpoint)

        assert endpoint.started.count(("t1", 0)) == 2
        assert endpoint.started.count(("t0", 0)) == 1
        assert [r["status"] for r in results] == ["succeeded", "succeeded"]
        assert len(rows) == 2


@pytest.mark.asyncio
class TestCancel:
    async def test_a_revoke_stops_the_plays_in_flight_and_the_rest(self):
        tests = TESTS[:3]
        ctx = _ctx(1, tests, celery_task_id="task-1")
        revoked = asyncio.Event()

        async def _hangs(ctx, play, test, penelope_agent=None):
            revoked.set()
            await asyncio.Event().wait()

        def _is_revoked(task_id):
            return revoked.is_set()

        _Writer.saved = []
        with (
            patch(f"{PLAY}.converse", new=_hangs),
            patch("rhesis.backend.jobs.execution.engine.writer.ResultWriter", _Writer),
            patch("rhesis.backend.jobs.execution.engine.loop.is_task_revoked", _is_revoked),
            patch("rhesis.backend.jobs.execution.engine.loop.asyncio.sleep", _fast_sleep),
        ):
            results = await run_loop(ctx, plays_of(tests, 1))

        assert ctx.cancelled is True
        assert [r["status"] for r in results] == ["cancelled"] * 3
        assert _Writer.saved == []

    async def test_the_deadline_fails_the_plays_left_with_the_reason(self):
        from rhesis.backend.jobs.execution.shared import RUN_TIME_LIMIT_ERROR

        tests = TESTS[:2]
        ctx = _ctx(1, tests, deadline=0.0)

        async def _hangs(ctx, play, test, penelope_agent=None):
            await asyncio.Event().wait()

        with (
            patch(f"{PLAY}.converse", new=_hangs),
            patch("rhesis.backend.jobs.execution.engine.writer.ResultWriter", _Writer),
            patch("rhesis.backend.jobs.execution.engine.loop.asyncio.sleep", _fast_sleep),
        ):
            results = await run_loop(ctx, plays_of(tests, 2))

        assert ctx.deadline_exceeded is True
        assert ctx.cancelled is False
        assert {r["status"] for r in results} == {"failed"}
        assert {r["error"] for r in results} == {RUN_TIME_LIMIT_ERROR}
        assert len(results) == 4


_real_sleep = asyncio.sleep


async def _fast_sleep(seconds, *args, **kwargs):
    """The watchdog polls every second; the plays' own sleeps stay real."""
    await _real_sleep(min(seconds, 0.01) if seconds >= 1 else seconds, *args, **kwargs)


def test_a_play_names_its_test_and_repeat():
    assert Play("t1", 2).key == ("t1", 2)
    assert Play("t1").key == ("t1", 0)
