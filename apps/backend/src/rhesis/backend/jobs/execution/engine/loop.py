"""The loop: every play of a run under one concurrency limit, then recovery passes.

A cancellation watchdog stops the plays in flight when the run is revoked or reaches its
deadline. Sequential mode is the same loop with a limit of 1.
"""

import asyncio
import logging
import time
from collections import Counter
from typing import Any, Dict, List

from rhesis.backend.app.services.invokers.common.errors import PERMANENT_TARGET_ERROR_TYPES
from rhesis.backend.app.utils.response_extractor import truncate_for_narration
from rhesis.backend.jobs.execution.engine.context import ExecutionContext
from rhesis.backend.jobs.execution.engine.play import Play, outcome, run_play
from rhesis.backend.jobs.execution.shared import (
    CALL_TIMEOUT_ERROR,
    PER_TEST_TIMEOUT_ERROR,
    RUN_TIME_LIMIT_ERROR,
    is_task_revoked,
)

logger = logging.getLogger(__name__)

# Per-play statuses the activity log narrates ahead of the throttle.
_NARRATED_FAILURE_STATUSES = frozenset({"failed", "endpoint_error"})

# How many of those may bypass the throttle per pass. Bounds the activity log when an
# endpoint rejects every test of a large run (one ActivityLogged row and session each).
_MAX_UNTHROTTLED_FAILURE_EMITS = 20

# How a per-play status reads in the activity log.
_NARRATED_STATUS_WORDING = {"endpoint_error": "endpoint error"}


async def _cancellation_watchdog(
    ctx: ExecutionContext, tasks: List[asyncio.Task], poll_interval: float = 1.0
) -> None:
    """Cancel the plays in flight when the Celery task is revoked or the deadline passes.

    Each play then gets a CancelledError at its next await (mid HTTP call, mid judging).
    Exits once it fires, or when cancelled after the plays finish on their own.
    """
    while True:
        await asyncio.sleep(poll_interval)
        if ctx.deadline is not None and time.monotonic() >= ctx.deadline:
            ctx.deadline_exceeded = True
            reason = "Run time limit reached"
        elif is_task_revoked(ctx.celery_task_id):
            ctx.cancelled = True
            reason = "Revoke detected"
        else:
            continue
        pending = [t for t in tasks if not t.done()]
        logger.info(f"{reason}: cancelling {len(pending)} plays in flight")
        for t in pending:
            t.cancel()
        return


def is_retriable_failure(result: Dict[str, Any]) -> bool:
    """Whether a failed play is worth another try in a recovery pass.

    Not retried: anything but a failure (skipped, cancelled, written), timeouts (a retry
    likely times out again), missing data, the run deadline, spend limits, and rejections
    the target issued itself, which fail the same way twice.
    """
    if result.get("status") != "failed":
        return False
    # Only target-attributable categories: EndpointService also marks its own unexpected
    # exceptions non-transient (internal_error), and those are what recovery is for.
    target_rejected_it = (
        result.get("transient") is False
        and result.get("error_type") in PERMANENT_TARGET_ERROR_TYPES
    )
    if target_rejected_it or result.get("refused"):
        return False
    error = result.get("error", "")
    return not error.startswith(
        (
            PER_TEST_TIMEOUT_ERROR,
            CALL_TIMEOUT_ERROR,
            "Test data not pre-fetched",
            RUN_TIME_LIMIT_ERROR,
        )
    )


class _Narrator:
    """Throttled activity-log lines for finished plays: at most ~20 a pass or one every 2s,
    plus the last, with failures ahead of the throttle up to a cap."""

    def __init__(self, ctx: ExecutionContext, total: int, on_emit: Any):
        self._ctx = ctx
        self._total = total
        self._on_emit = on_emit
        self._done = 0
        self._failures = 0
        self._last_emit = time.monotonic()
        self._interval = max(1, total // 20) if total else 1

    def finished(self, play: Play, result: Dict[str, Any]) -> None:
        self._done += 1
        if not (self._on_emit and self._total):
            return
        status = result.get("status", "failed")
        is_failure = status in _NARRATED_FAILURE_STATUSES
        if is_failure:
            self._failures += 1
        now = time.monotonic()
        if not (
            (is_failure and self._failures <= _MAX_UNTHROTTLED_FAILURE_EMITS)
            or self._done % self._interval == 0
            or self._done == self._total
            or now - self._last_emit > 2.0
        ):
            return
        try:
            data = self._ctx.test_data.get(play.test_id) or {}
            topic = getattr(getattr(data.get("test"), "topic", None), "name", None)
            label = f" — {topic}" if topic else ""
            error = result.get("error", "")
            # Bounded: an invocation error carries the target's whole response body.
            suffix = f": {truncate_for_narration(error)}" if error and is_failure else ""
            wording = _NARRATED_STATUS_WORDING.get(status, status)
            self._on_emit(f"Test {self._done}/{self._total} {wording}{label}{suffix}")
            self._last_emit = now
        except Exception:
            pass


def _settled(play: Play, raw: Any, ctx: ExecutionContext) -> Dict[str, Any]:
    """A play's result from what its task returned or raised."""
    if isinstance(raw, asyncio.CancelledError) and ctx.deadline_exceeded:
        # A failure, not a cancellation: nobody asked to stop, and the row tells the user why.
        return outcome(play, "failed", error=RUN_TIME_LIMIT_ERROR)
    if isinstance(raw, asyncio.CancelledError):
        return outcome(play, "cancelled")
    if isinstance(raw, Exception):
        logger.error(f"Test {play.test_id} raised: {raw}")
        return outcome(play, "failed", error=str(raw), exception_type=type(raw).__name__)
    return raw


async def _gather(
    ctx: ExecutionContext,
    plays: List[Play],
    semaphore: asyncio.Semaphore,
    penelope_agent: Any,
    evaluator: Any,
    narrator: Any = None,
    on_emit: Any = None,
    on_test_phase: Any = None,
) -> List[Dict[str, Any]]:
    """Run ``plays`` as tasks under the limit and gather their results, in order.

    Tasks take the limit in the order they were made, so plays start in list order. No
    progress callback: each play ticks the job's counter as it is written (persist.py).
    """
    left = Counter(play.test_id for play in plays)

    async def _tracked(play: Play) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        try:
            async with semaphore:
                result = await run_play(
                    ctx, play, penelope_agent, evaluator, on_emit, on_test_phase
                )
            return result
        finally:
            left[play.test_id] -= 1
            if not left[play.test_id]:
                ctx.input_files.pop(play.test_id, None)
            # A play cancelled before it finished has nothing to narrate.
            if narrator is not None and result:
                narrator.finished(play, result)

    tasks = [asyncio.create_task(_tracked(play)) for play in plays]
    watchdog = asyncio.create_task(_cancellation_watchdog(ctx, tasks))
    try:
        raw = await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        watchdog.cancel()
        await asyncio.gather(watchdog, return_exceptions=True)
    return [_settled(play, result, ctx) for play, result in zip(plays, raw, strict=True)]


async def _recover(
    ctx: ExecutionContext,
    plays: List[Play],
    results: List[Dict[str, Any]],
    semaphore: asyncio.Semaphore,
    penelope_agent: Any,
    evaluator: Any,
    on_test_phase: Any,
) -> List[Dict[str, Any]]:
    """Up to ``ctx.recovery_rounds`` more passes over the plays whose failure looks
    transient. The live grid keeps ticking through them; the activity log doesn't, so the
    main pass's count stays right."""
    by_key = {play.key: result for play, result in zip(plays, results, strict=True)}
    for round_number in range(1, ctx.recovery_rounds + 1):
        if ctx.deadline_exceeded or ctx.cancelled:
            break
        retry = [play for play in plays if is_retriable_failure(by_key[play.key])]
        if not retry:
            break
        logger.info(
            f"Recovery pass {round_number}/{ctx.recovery_rounds}: retrying {len(retry)} plays"
        )
        retried = await _gather(
            ctx, retry, semaphore, penelope_agent, evaluator, on_test_phase=on_test_phase
        )
        recovered = 0
        for play, result in zip(retry, retried, strict=True):
            by_key[play.key] = result
            if result.get("status") == "succeeded":
                recovered += 1
            else:
                logger.warning(
                    f"Recovery pass: test {play.test_id} still {result.get('status')}: "
                    f"{result.get('error', '')}"
                )
        logger.info(f"Recovery pass {round_number}: {recovered}/{len(retry)} recovered")
    return [by_key[play.key] for play in plays]


async def _penelope(ctx: ExecutionContext, plays: List[Play]) -> Any:
    """One Penelope for every simulated play of the run, or None when none simulates or the
    run has no execution model (each simulated play then reports Error)."""
    from rhesis.backend.jobs.execution.conversation import penelope_agent

    simulates = any(
        ctx.test_data[play.test_id]["test"].simulate
        for play in plays
        if play.test_id in ctx.test_data
    )
    if not simulates:
        return None
    if not ctx.execution_model:
        logger.error("No execution model was built, so simulated tests will not run")
        return None
    agent = penelope_agent(ctx.execution_model)
    # Credentials fetched once, so the plays don't race to fetch them.
    await agent.model.warmup()
    return agent


def _evaluator(ctx: ExecutionContext) -> Any:
    """One evaluator for the run. No session: it closed before the loop, and per-metric
    judge models were resolved in prefetch."""
    if not ctx.has_metrics:
        return None
    from rhesis.backend.metrics.evaluator import MetricEvaluator

    return MetricEvaluator(
        model=ctx.evaluation_model,
        text_model=ctx.evaluation_text_model,
        connector_metric_sender=ctx.connector_metric_sender,
        metric_models=ctx.metric_models,
        require_model=True,
        unreported_targets=ctx.unreported_targets,
    )


async def run_loop(
    ctx: ExecutionContext,
    plays: List[Play],
    on_emit: Any = None,
    on_test_phase: Any = None,
) -> List[Dict[str, Any]]:
    """Run every play under ``ctx.batch_concurrency``, then the recovery passes."""
    from rhesis.backend.jobs.execution.engine.writer import ResultWriter

    semaphore = asyncio.Semaphore(ctx.batch_concurrency)
    penelope_agent = await _penelope(ctx, plays)
    evaluator = _evaluator(ctx)
    ctx.result_writer = ResultWriter(ctx)
    try:
        results = await _gather(
            ctx,
            plays,
            semaphore,
            penelope_agent,
            evaluator,
            _Narrator(ctx, len(plays), on_emit),
            on_emit,
            on_test_phase,
        )
        if ctx.recovery_rounds > 0:
            results = await _recover(
                ctx, plays, results, semaphore, penelope_agent, evaluator, on_test_phase
            )
        return results
    finally:
        for task in ctx.contract_tasks.values():
            task.cancel()
        writer, ctx.result_writer = ctx.result_writer, None
        await writer.close()
