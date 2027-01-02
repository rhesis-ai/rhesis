"""Runs a test run's tests: each gets its output, is scored and is saved.

A test holds an endpoint slot only while it gets its output. Scoring has a limit of its own,
so slow judges don't leave the endpoint idle. A sequential run is one with a single
endpoint slot.
"""

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Union

from tenacity import (
    AsyncRetrying,
    before_sleep_log,
    stop_after_attempt,
    wait_exponential,
)

from rhesis.backend.app.services.dev_run.effects import (
    ProbeTarget,
    finish_effects,
    probe_target,
    start_effects,
)
from rhesis.backend.app.services.invokers.common.errors import PERMANENT_TARGET_ERROR_TYPES
from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.app.utils.response_extractor import truncate_for_narration
from rhesis.backend.jobs.execution.batch.context import ExecutionContext, per_test_timeout_error
from rhesis.backend.jobs.execution.batch.evaluation import has_metrics_to_score, score
from rhesis.backend.jobs.execution.batch.invocation import (
    TestOutput,
    get_output,
    needs_preparation,
    prepare_test,
)
from rhesis.backend.jobs.execution.modes import is_multi_turn_test
from rhesis.backend.jobs.execution.shared import (
    CALL_TIMEOUT_ERROR,
    PER_TEST_TIMEOUT_ERROR,
    RUN_TIME_LIMIT_ERROR,
    SAVE_FAILED_ERROR,
)
from rhesis.backend.jobs.revocation import revoked_event
from rhesis.sdk.models.base import ModelCallRefused

logger = logging.getLogger(__name__)

# Per-test statuses the activity log narrates ahead of the throttle.
_NARRATED_FAILURE_STATUSES = frozenset({"failed", "endpoint_error"})

# How many of those may bypass the throttle per batch. Bounds the blast radius when an
# endpoint rejects every test in a large run, which is otherwise one ActivityLogged row
# (and one DB session) per test -- ~4,000 for a 4,000-test run.
_MAX_UNTHROTTLED_FAILURE_EMITS = 20

# How a per-test status reads in the activity log. "endpoint_error" would otherwise
# surface as a bare enum value to someone reading the Jobs page.
_NARRATED_STATUS_WORDING = {"endpoint_error": "endpoint error"}

# A failed save is retried by itself: the endpoint and the judges already did their work.
# The waits add up to 31 seconds, to outlast a short database outage.
_SAVE_ATTEMPTS = 6
_SAVE_RETRY_WAIT = 1.0


@dataclass
class _Limits:
    """How many of a run's tests may be in each step at once."""

    #: Loading files and interpreting contracts, while the test queues for the endpoint.
    preparing: asyncio.Semaphore
    #: Getting an output. This is the run's concurrency, as the user set it.
    endpoint: asyncio.Semaphore
    scoring: asyncio.Semaphore
    #: Outputs in hand and not saved yet. When judges fall behind, tests keep their endpoint
    #: slot until there is room, which bounds memory and what a stopped run loses.
    unsaved: asyncio.Semaphore

    @classmethod
    def of(cls, ctx: ExecutionContext) -> "_Limits":
        return cls(
            preparing=asyncio.Semaphore(ctx.scoring_concurrency),
            endpoint=asyncio.Semaphore(ctx.batch_concurrency),
            scoring=asyncio.Semaphore(ctx.scoring_concurrency),
            unsaved=asyncio.Semaphore(2 * ctx.scoring_concurrency),
        )


# ---------------------------------------------------------------------------
# Cancellation watchdog
# ---------------------------------------------------------------------------


async def _wait_for_stop(ctx: ExecutionContext) -> str:
    """Return why the run has to stop, once it does: its deadline passed or it was revoked."""
    with revoked_event(ctx.celery_task_id) as revoked:
        left = None if ctx.deadline is None else ctx.deadline - time.monotonic()
        # Checked first: waiting for no time at all would let the tests start.
        if left is None or left > 0:
            try:
                await asyncio.wait_for(revoked.wait(), timeout=left)
                return "Revoke detected"
            except TimeoutError:
                pass
        ctx.deadline_exceeded = True
        return "Run time limit reached"


async def _cancellation_watchdog(ctx: ExecutionContext, tasks: List[asyncio.Task]) -> None:
    """Cancel all batch tasks when the Celery task is revoked or the run's deadline passes.

    Runs as a sibling asyncio Task alongside the test fan-out.  When it fires,
    each test Task receives a CancelledError at its next await point (i.e. mid
    HTTP call, mid metric evaluation, etc.). The watchdog exits as soon as it
    fires or is itself cancelled by run_batch after the tests finish naturally.
    """
    reason = await _wait_for_stop(ctx)
    pending = [t for t in tasks if not t.done()]
    logger.info(f"[BATCH] {reason} — cancelling {len(pending)} in-flight tasks")
    for t in pending:
        t.cancel()


# ---------------------------------------------------------------------------
# Recovery pass helpers
# ---------------------------------------------------------------------------


def _failure_result(test_id: str, exc: BaseException, execution_time: float) -> Dict[str, Any]:
    """Build the per-test failure dict, keeping whatever the invoker classified.

    ``str(exc)`` alone loses the status code and error category, which are what
    ``_persist_failed_results`` needs to write a recognisable endpoint-failure record and
    what ``_is_retriable_failure`` needs to avoid re-invoking a permanent rejection.
    """
    failure: Dict[str, Any] = {
        "test_id": test_id,
        "status": "failed",
        "error": str(exc),
        "execution_time": execution_time,
        "exception_type": type(exc).__name__,
    }
    # A per-minute limit is transient: the recovery pass may retry it.
    if isinstance(exc, ModelCallRefused) and not getattr(exc, "transient", False):
        failure["refused"] = True

    status_code = getattr(exc, "status_code", None)
    if status_code is not None:
        failure["status_code"] = status_code
    error_type = getattr(exc, "error_type", None)
    if error_type:
        failure["error_type"] = error_type
    transient = getattr(exc, "transient", None)
    if transient is not None:
        failure["transient"] = transient

    return failure


def _is_retriable_failure(result: Dict[str, Any]) -> bool:
    """Return True for transient failures that are worth retrying.

    Excluded from retries:
    - ``cancelled``  — deliberately stopped, don't re-invoke
    - ``skipped``    — idempotency guard, no-op on retry
    - ``succeeded``  — already done
    - Timeout        — the endpoint was too slow; a retry will likely timeout again
    - Missing data   — pre-fetch issue, won't resolve on retry
    - Failed save    — saving was already retried; the test itself went fine
    - Rejections the target issued itself (4xx, bad endpoint config) — see below
    """
    if result.get("status") != "failed":
        return False

    # A rejection the target itself issued fails identically on a second attempt, so
    # re-invoking only spends another call against the user's endpoint. A run whose every
    # test is rejected used to hit the target twice over.
    #
    # Restricted to target-attributable categories rather than trusting `transient` alone:
    # EndpointService also marks its own unexpected exceptions non-transient
    # (error_type="internal_error"), and those are precisely the "unexpected exceptions"
    # this function's docstring promises a recovery round to.
    target_rejected_it = (
        result.get("transient") is False
        and result.get("error_type") in PERMANENT_TARGET_ERROR_TYPES
    )
    if target_rejected_it:
        return False

    # A spend limit refuses the retry too, whether ours or relayed from the platform.
    if result.get("refused"):
        return False

    error = result.get("error", "")
    if error.startswith(
        (
            PER_TEST_TIMEOUT_ERROR,
            CALL_TIMEOUT_ERROR,
            "Test data not pre-fetched",
            RUN_TIME_LIMIT_ERROR,
            SAVE_FAILED_ERROR,
        )
    ):
        return False
    return True


async def _run_gather(
    ctx: ExecutionContext,
    test_ids: List[str],
    limits: _Limits,
    penelope_agent: Any,
    evaluator: Any,
    progress_base: int = 0,
    progress_total: int = 0,
    on_emit: Any = None,
    on_test_phase: Any = None,
) -> List[Dict[str, Any]]:
    """Fan out test_ids as asyncio Tasks and gather results.

    No per-test progress callback here: the job's counter is ticked inside
    ``persist_result``'s transaction (see batch/persist.py), so a test costs
    one bookkeeping session, not two. ``current`` below is only for the
    narration text.
    """
    completed_count = 0
    last_emit_time = time.monotonic()
    narrated_failures = 0
    # At most ~20 progress lines per batch, or one every 2s, whichever comes
    # first, plus always the last one. Emitting every single test completion
    # was producing ~4,000 ActivityLogged events (each opening a DB session)
    # for a single 4,000-test run.
    emit_interval = max(1, progress_total // 20) if progress_total else 1

    async def _tracked(test_id: str) -> Dict[str, Any]:
        nonlocal completed_count, last_emit_time, narrated_failures
        td = ctx.test_data.get(test_id)
        test_obj = td.get("test") if td else None
        cat_obj = getattr(test_obj, "category", None)
        category = getattr(cat_obj, "name", None) or ""
        status = "failed"
        result: Dict[str, Any] = {}
        try:
            result = await _execute_single_test(
                ctx,
                test_id,
                limits,
                penelope_agent,
                evaluator,
                on_emit=on_emit,
                on_test_phase=on_test_phase,
            )
            status = result.get("status", "completed")
            return result
        finally:
            completed_count += 1
            current = progress_base + completed_count
            if on_emit and progress_total:
                now = time.monotonic()
                # Failures skip the throttle -- they carry the error text, which is the
                # whole reason to read the activity log. An endpoint rejection counts as
                # one: it answers "why did this run produce nothing?", and throttling it
                # away would leave a wholly-rejected run looking like it simply ran.
                #
                # Capped, though, because the old assumption that failures "are rare
                # enough" does not hold for a rejecting endpoint: it fails *every* test,
                # so an uncapped bypass would reintroduce the very per-test event volume
                # the throttle exists to prevent. Past the cap they fall back to normal
                # throttling, and the "Batch complete" line still reports the full count.
                is_failure = status in _NARRATED_FAILURE_STATUSES
                if is_failure:
                    narrated_failures += 1
                if (
                    (is_failure and narrated_failures <= _MAX_UNTHROTTLED_FAILURE_EMITS)
                    or current % emit_interval == 0
                    or current == progress_total
                    or now - last_emit_time > 2.0
                ):
                    try:
                        label = f" — {category}" if category else ""
                        error = result.get("error", "") if isinstance(result, dict) else ""
                        # Bounded for the same reason the count is: a stringified
                        # invocation error carries the target's whole response body, and
                        # this line becomes an ActivityLog row. The full text is kept in
                        # test_output.
                        suffix = (
                            f": {truncate_for_narration(error)}" if error and is_failure else ""
                        )
                        wording = _NARRATED_STATUS_WORDING.get(status, status)
                        on_emit(f"Test {current}/{progress_total} {wording}{label}{suffix}")
                        last_emit_time = now
                    except Exception:
                        pass

    tasks: List[asyncio.Task] = []
    # Created first, so a run that is already stopped starts no test.
    watchdog = asyncio.create_task(_cancellation_watchdog(ctx, tasks))
    tasks.extend(asyncio.create_task(_tracked(test_id)) for test_id in test_ids)
    try:
        raw = await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        watchdog.cancel()
        await asyncio.gather(watchdog, return_exceptions=True)

    results: List[Dict[str, Any]] = []
    for test_id, result in zip(test_ids, raw, strict=True):
        if isinstance(result, asyncio.CancelledError) and ctx.deadline_exceeded:
            # A failure, not a cancellation: nobody asked to stop, and the row tells the user why.
            results.append(
                {
                    "test_id": test_id,
                    "status": "failed",
                    "error": RUN_TIME_LIMIT_ERROR,
                    "execution_time": 0,
                }
            )
        elif isinstance(result, asyncio.CancelledError):
            logger.info(f"[BATCH] Test {test_id} cancelled mid-flight")
            results.append({"test_id": test_id, "status": "cancelled", "execution_time": 0})
        elif isinstance(result, Exception):
            logger.error(f"[BATCH] Test {test_id} raised exception: {result}")
            results.append(
                {
                    "test_id": test_id,
                    "status": "failed",
                    "error": str(result),
                    "execution_time": 0,
                    "exception_type": type(result).__name__,
                }
            )
        else:
            results.append(result)
    return results


# ---------------------------------------------------------------------------
# Top-level batch runner
# ---------------------------------------------------------------------------


async def build_penelope(ctx: ExecutionContext) -> Any:
    """One agent for all conversations; what belongs to a test is made inside its run."""
    from rhesis.backend.app.utils.usage_tracking import stamp_usage_provenance
    from rhesis.backend.app.utils.user_model_utils import ensure_language_model
    from rhesis.penelope import PenelopeAgent

    # Penelope is a separate package and cannot stamp usage provenance itself. The
    # model is already stamped by resolve_model, and ensure_language_model keeps the
    # guarantee if a bare provider string ever reaches here, since PenelopeAgent's
    # own string branch is an unstamped get_model.
    agent = PenelopeAgent(model=ensure_language_model(ctx.execution_model))
    stamp_usage_provenance(agent.model, metered=True)
    # Fetch credentials once, so the tests find a warm cache instead of racing for them.
    await agent.model.warmup()
    return agent


def build_evaluator(ctx: ExecutionContext) -> Any:
    """One evaluator for all tests (it keeps no state)."""
    from rhesis.backend.metrics.evaluator import MetricEvaluator

    return MetricEvaluator(
        model=ctx.evaluation_model,
        text_model=ctx.evaluation_text_model,
        connector_metric_sender=ctx.connector_metric_sender,
        # No `db` here on purpose: the session closed before this point. Judge
        # models for per-metric `model_id` overrides were resolved in prefetch.
        metric_models=ctx.metric_models,
        require_model=True,
        unreported_targets=ctx.unreported_targets,
        evaluation_timeout=ctx.evaluation_timeout,
    )


async def run_batch(
    ctx: ExecutionContext,
    test_ids: List[str],
    on_emit: Any = None,
    on_test_phase: Any = None,
) -> List[Dict[str, Any]]:
    """Async entry point: run all tests, within the run's limits.

    After the main pass, up to ``ctx.recovery_rounds`` additional passes are run
    for tests whose failure looks transient (network errors, unexpected
    exceptions).  Timeouts, cancellations and failed saves are not retried.

    No progress callback: progress is written with each result (see
    ``_run_gather``), and the caller reports the final count once the batch
    is done.
    """
    limits = _Limits.of(ctx)

    penelope_agent = None
    # A re-score replays stored conversations, so it starts no Penelope and has no
    # execution model (see app/services/run_models.py).
    has_multi_turn = ctx.stored_outputs is None and any(
        is_multi_turn_test(ctx.test_data.get(tid, {}).get("test")) for tid in test_ids
    )
    if has_multi_turn and not ctx.execution_model:
        # Each multi-turn test reports this as an Error (see invocation._simulate).
        logger.error("[BATCH] No execution model was built, so multi-turn tests will not run")
    elif has_multi_turn:
        penelope_agent = await build_penelope(ctx)

    evaluator = build_evaluator(ctx) if ctx.has_metrics else None

    # Snapshot test data before the main pass so recovery rounds can restore it
    # for tests whose data was popped in the finally block of _execute_single_test.
    # Also stored on ctx so execute_tests_as_batch can persist error records for
    # tests that fail without ever writing a DB row.
    test_data_snapshot = dict(ctx.test_data)
    ctx.test_data_snapshot = test_data_snapshot

    from rhesis.backend.jobs.execution.batch.writer import ResultWriter

    ctx.result_writer = ResultWriter(ctx)
    ctx.preparation_pool = ThreadPoolExecutor(
        max_workers=ctx.scoring_concurrency, thread_name_prefix="test-preparation"
    )
    try:
        return await _run_passes(
            ctx, test_ids, limits, penelope_agent, evaluator, on_emit, on_test_phase
        )
    finally:
        pool, ctx.preparation_pool = ctx.preparation_pool, None
        # Not waited for: a cancelled run would otherwise sit out the model calls in progress.
        pool.shutdown(wait=False, cancel_futures=True)
        writer, ctx.result_writer = ctx.result_writer, None
        await writer.close()


async def _run_passes(
    ctx: ExecutionContext,
    test_ids: List[str],
    limits: _Limits,
    penelope_agent: Any,
    evaluator: Any,
    on_emit: Any,
    on_test_phase: Any,
) -> List[Dict[str, Any]]:
    """The main pass, then the recovery passes for tests whose failure looks transient."""
    test_data_snapshot = ctx.test_data_snapshot

    # --- Main pass ---
    total = len(test_ids)
    ctx.rounds_left = ctx.recovery_rounds
    results = await _run_gather(
        ctx,
        test_ids,
        limits,
        penelope_agent,
        evaluator,
        progress_base=0,
        progress_total=total,
        on_emit=on_emit,
        on_test_phase=on_test_phase,
    )

    # --- Recovery passes ---
    if ctx.recovery_rounds > 0:
        result_map: Dict[str, Dict[str, Any]] = {r["test_id"]: r for r in results}

        for recovery_round in range(ctx.recovery_rounds):
            if ctx.deadline_exceeded:
                break
            retry_ids = [tid for tid in test_ids if _is_retriable_failure(result_map.get(tid, {}))]
            if not retry_ids:
                break

            ctx.rounds_left = ctx.recovery_rounds - recovery_round - 1
            logger.info(
                f"[BATCH] Recovery pass {recovery_round + 1}/{ctx.recovery_rounds}: "
                f"retrying {len(retry_ids)} failed test(s): {retry_ids}"
            )

            # Restore pre-fetched data so _execute_single_test can run again.
            for tid in retry_ids:
                if tid in test_data_snapshot:
                    ctx.test_data[tid] = test_data_snapshot[tid]
                else:
                    logger.warning(f"[BATCH] Recovery pass: no snapshot data for {tid}, skipping")
                    retry_ids = [t for t in retry_ids if t != tid]

            # on_test_phase is threaded through here (unlike on_emit, which
            # would double-count against progress_total) so the live grid
            # keeps ticking through recovery instead of freezing on the last
            # main-pass state.
            recovery_results = await _run_gather(
                ctx,
                retry_ids,
                limits,
                penelope_agent,
                evaluator,
                on_test_phase=on_test_phase,
            )

            recovered = 0
            for recovery_result in recovery_results:
                tid = recovery_result["test_id"]
                prev_status = result_map.get(tid, {}).get("status")
                result_map[tid] = recovery_result
                if recovery_result.get("status") == "succeeded":
                    recovered += 1
                    logger.info(f"[BATCH] Recovery pass recovered test {tid} (was: {prev_status})")
                else:
                    logger.warning(
                        f"[BATCH] Recovery pass test {tid} still {recovery_result.get('status')}: "
                        f"{recovery_result.get('error', '')}"
                    )

            logger.info(
                f"[BATCH] Recovery pass {recovery_round + 1} complete: "
                f"{recovered}/{len(retry_ids)} recovered"
            )

        # Preserve original ordering.
        results = [result_map[tid] for tid in test_ids]

    return results


# ---------------------------------------------------------------------------
# Per-test coroutine
# ---------------------------------------------------------------------------


async def _persist_to_completion(persist: Any, *args: Any) -> None:
    """Run *persist* in a thread and let it finish even if this task is cancelled.

    A cancel (revoke or run deadline) would otherwise return while the thread is still
    writing the row, and the error sweep in batch/__init__ could then add a second one.
    """
    write = asyncio.ensure_future(asyncio.to_thread(persist, *args))
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        await asyncio.gather(write, return_exceptions=True)
        raise


async def _save_with_retry(ctx: ExecutionContext, *args: Any) -> None:
    await AsyncRetrying(
        stop=stop_after_attempt(_SAVE_ATTEMPTS),
        wait=wait_exponential(multiplier=_SAVE_RETRY_WAIT),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )(_save_result, ctx, *args)


async def _save_result(ctx: ExecutionContext, *args: Any) -> None:
    """Save a finished test: on the batch's writer, else on a session of its own."""
    if ctx.result_writer is not None:
        await ctx.result_writer.save(*args)
        return
    from rhesis.backend.jobs.execution.batch.persist import persist_result

    await _persist_to_completion(persist_result, ctx, *args)


def _effects_target(ctx: ExecutionContext) -> Optional[ProbeTarget]:
    if ctx.stored_outputs is not None:
        return None
    return probe_target(
        ctx.test_config,
        ctx.project_id,
        ctx.endpoint.environment if ctx.endpoint else None,
        ctx.organization_id,
        ctx.user_id,
    )


async def _output_within_limit(
    ctx: ExecutionContext,
    test: Any,
    test_id: str,
    prompt_content: str,
    penelope_agent: Any,
    preparation: Optional[asyncio.Task],
) -> Union[TestOutput, Dict[str, Any]]:
    """The test's output under its time limit, or the failure to report for it.

    Waiting for its preparation counts. Probes don't, and read state around live calls only.
    """
    test_execution_context = {
        "test_run_id": str(ctx.test_run.id),
        "test_id": test_id,
        "test_configuration_id": str(ctx.test_config.id),
        "trial_index": ctx.trial_index,
    }
    started = time.monotonic()
    limit: Optional[asyncio.Timeout] = None
    try:
        effects = await start_effects(_effects_target(ctx), test_execution_context)
        # Its time starts when it is created.
        limit = asyncio.timeout(ctx.per_test_timeout)
        async with limit:
            if preparation:
                await preparation
            output = await get_output(
                ctx, test, test_id, prompt_content, test_execution_context, penelope_agent
            )
        await finish_effects(effects, output.response)
        return output
    except Exception as e:
        elapsed = (time.monotonic() - started) * 1000
        if isinstance(e, TimeoutError) and limit and limit.expired():
            logger.error(f"[BATCH] Test {test_id} timed out after {ctx.per_test_timeout}s")
            return {
                "test_id": test_id,
                "status": "failed",
                "error": per_test_timeout_error(ctx),
                "execution_time": elapsed,
            }
        logger.error(f"[BATCH] Test {test_id} failed: {e!r}", exc_info=True)
        failure = _failure_result(test_id, e, elapsed)
        if isinstance(e, TimeoutError):
            # Raised inside the test after its own retries, not by this limit.
            failure["error"] = f"{CALL_TIMEOUT_ERROR}: {e}" if str(e) else CALL_TIMEOUT_ERROR
        return failure


async def _score_and_save(
    ctx: ExecutionContext,
    test_data: Dict[str, Any],
    test_id: str,
    output: TestOutput,
    limits: _Limits,
    evaluator: Any,
    on_emit: Any,
) -> Dict[str, Any]:
    test = test_data["test"]
    if output.endpoint_failure:
        summary = output.endpoint_failure["summary"]
        logger.info(f"[BATCH] Test {test_id}: {summary}, skipping metrics")
        if on_emit:
            on_emit(f"  {summary}, skipping metrics")

    judged = output.scoreable and has_metrics_to_score(ctx, test, test_id)
    async with limits.scoring if judged else nullcontext():
        metrics = await score(
            ctx,
            evaluator,
            test,
            test_id,
            output,
            test_data["prompt_content"],
            test_data["expected_response"],
            on_emit,
        )

    done: Dict[str, Any] = {"test_id": test_id, "execution_time": output.execution_time}
    try:
        await _save_with_retry(
            ctx,
            test_id,
            test,
            output.response,
            metrics,
            output.traces,
            output.execution_time,
            is_multi_turn_test(test),
        )
    except Exception as e:
        logger.error(f"[BATCH] Persist failed for {test_id}: {e}", exc_info=True)
        return {**done, "status": "failed", "error": f"{SAVE_FAILED_ERROR}: {e}"}
    # A cancel during the save skips this. Saving the traces again is harmless: stored spans
    # are left alone.
    ctx.unsaved_traces.pop(test_id, None)

    if output.endpoint_failure:
        # Saved as an Error row, so there is nothing to retry or left to write ("failed"),
        # but calling it a success would hide that the endpoint rejected the run.
        return {
            **done,
            "status": "endpoint_error",
            "error": output.endpoint_failure["message"],
            "status_code": output.endpoint_failure.get("status_code"),
            "metrics": metrics,
        }
    return {**done, "status": "succeeded", "metrics": metrics}


async def _prepare_within_limit(
    ctx: ExecutionContext, test: Any, test_id: str, limits: _Limits
) -> None:
    async with limits.preparing:
        await prepare_test(ctx, test, test_id)


async def _execute_single_test(
    ctx: ExecutionContext,
    test_id: str,
    limits: _Limits,
    penelope_agent: Any = None,
    evaluator: Any = None,
    on_emit: Any = None,
    on_test_phase: Any = None,
) -> Dict[str, Any]:
    """One test of any type, from its preparation to its saved row."""

    def report(phase: TestPhase) -> None:
        if on_test_phase:
            try:
                on_test_phase(test_id, phase)
            except Exception:
                logger.debug(f"on_test_phase({phase.value}) failed", exc_info=True)

    preparation = None
    # DONE is reported on every way out: without it the grid's completed count would never
    # reach the total.
    try:
        if test_id in ctx.existing_result_ids:
            logger.info(f"[BATCH] Skipping test {test_id}: result already exists")
            return {"test_id": test_id, "status": "skipped", "execution_time": 0}
        test_data = ctx.test_data.get(test_id)
        if not test_data:
            return {
                "test_id": test_id,
                "status": "failed",
                "error": "Test data not pre-fetched",
                "execution_time": 0,
            }
        test = test_data["test"]

        # Runs while the test queues for its endpoint slot, so tests keep their order: a
        # sequential run promises it.
        if needs_preparation(ctx, test, test_id):
            preparation = asyncio.create_task(_prepare_within_limit(ctx, test, test_id, limits))

        async with limits.endpoint:
            report(TestPhase.GENERATING)
            output = await _output_within_limit(
                ctx, test, test_id, test_data["prompt_content"], penelope_agent, preparation
            )
            if not isinstance(output, TestOutput):
                return output
            report(TestPhase.EVALUATING)
            await limits.unsaved.acquire()
        try:
            return await _score_and_save(
                ctx, test_data, test_id, output, limits, evaluator, on_emit
            )
        finally:
            limits.unsaved.release()
    finally:
        if preparation:
            preparation.cancel()
        ctx.test_data.pop(test_id, None)
        report(TestPhase.DONE)
