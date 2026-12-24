"""
Async batch runner — semaphore-gated concurrent test execution.

Contains the ``asyncio.gather``-based runner and the per-test coroutine.
Delegates to `invocation.py` and `evaluation.py`.
"""

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

from rhesis.backend.app.services.dev_run.effects import (
    ProbeTarget,
    finish_effects,
    probe_target,
    start_effects,
)
from rhesis.backend.app.services.invokers.common.errors import PERMANENT_TARGET_ERROR_TYPES
from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.app.utils.response_extractor import (
    has_endpoint_failure_in_result,
    is_unfinished_conversation,
    summarize_endpoint_failure,
    truncate_for_narration,
)
from rhesis.backend.jobs.execution.batch.context import ExecutionContext, per_test_timeout_error
from rhesis.backend.jobs.execution.batch.evaluation import evaluate_metrics
from rhesis.backend.jobs.execution.batch.invocation import is_multi_turn_test, run_test
from rhesis.backend.jobs.execution.shared import (
    CALL_TIMEOUT_ERROR,
    PER_TEST_TIMEOUT_ERROR,
    RUN_TIME_LIMIT_ERROR,
    is_task_revoked,
)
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


# ---------------------------------------------------------------------------
# Cancellation watchdog
# ---------------------------------------------------------------------------


async def _cancellation_watchdog(
    ctx: ExecutionContext,
    tasks: List[asyncio.Task],
    poll_interval: float = 1.0,
) -> None:
    """Cancel all batch tasks when the Celery task is revoked or the run's deadline passes.

    Runs as a sibling asyncio Task alongside the test fan-out.  When it fires,
    each test Task receives a CancelledError at its next await point (i.e. mid
    HTTP call, mid metric evaluation, etc.). The watchdog exits as soon as it
    fires or is itself cancelled by run_batch after the tests finish naturally.
    """
    while True:
        await asyncio.sleep(poll_interval)
        if ctx.deadline is not None and time.monotonic() >= ctx.deadline:
            ctx.deadline_exceeded = True
            reason = "Run time limit reached"
        elif is_task_revoked(ctx.celery_task_id):
            reason = "Revoke detected"
        else:
            continue
        pending = [t for t in tasks if not t.done()]
        logger.info(f"[BATCH] {reason} — cancelling {len(pending)} in-flight tasks")
        for t in pending:
            t.cancel()
        return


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
        )
    ):
        return False
    return True


def _unscoreable_output(
    test_id: str,
    output: Dict[str, Any],
    contract_usable: bool,
    on_emit: Any,
) -> tuple[bool, Optional[Dict[str, Any]]]:
    """Whether a test's output must be stored without metrics, plus any endpoint failure.

    Checked before the metric evaluator, which would otherwise score configured metrics
    against an error output or a partial transcript.
    """
    if not contract_usable:
        # The conversation was never run (see invocation._run_multi_turn).
        logger.info(f"[BATCH] Test {test_id} reported as Error: evaluation contract was not usable")
        return True, None
    if has_endpoint_failure_in_result(output):
        endpoint_failure = summarize_endpoint_failure(output)
        logger.info(
            f"[BATCH] Endpoint failure for test {test_id} "
            f"(status_code={(endpoint_failure or {}).get('status_code')}); "
            f"skipping metrics"
        )
        if on_emit and endpoint_failure:
            on_emit(f"  {endpoint_failure['summary']}, skipping metrics")
        return True, endpoint_failure
    if is_unfinished_conversation(output):
        # A partial transcript; a verdict on it would be about a test that never ran.
        logger.info(
            f"[BATCH] Test {test_id} reported as Error: Penelope stopped the conversation early"
        )
        return True, None
    return False, None


async def _run_gather(
    ctx: ExecutionContext,
    test_ids: List[str],
    semaphore: asyncio.Semaphore,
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
                semaphore,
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

    tasks = [asyncio.create_task(_tracked(test_id)) for test_id in test_ids]
    watchdog = asyncio.create_task(_cancellation_watchdog(ctx, tasks))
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


async def run_batch(
    ctx: ExecutionContext,
    test_ids: List[str],
    on_emit: Any = None,
    on_test_phase: Any = None,
) -> List[Dict[str, Any]]:
    """Async entry point: run all tests with semaphore-gated concurrency.

    After the main pass, up to ``ctx.recovery_rounds`` additional passes are run
    for tests whose failure looks transient (network errors, unexpected
    exceptions, persist failures).  Timeouts and cancellations are not retried.

    No progress callback: progress is written with each result (see
    ``_run_gather``), and the caller reports the final count once the batch
    is done.
    """
    semaphore = asyncio.Semaphore(ctx.batch_concurrency)

    # Create a single PenelopeAgent for the batch (model + metrics are shared;
    # per-test state is created fresh inside a_execute_test).
    penelope_agent = None
    # A re-score replays stored conversations, so it starts no Penelope and has no
    # execution model (see app/services/run_models.py).
    has_multi_turn = ctx.stored_outputs is None and any(
        is_multi_turn_test(ctx.test_data.get(tid, {}).get("test")) for tid in test_ids
    )
    if has_multi_turn and not ctx.execution_model:
        # Each multi-turn test reports this as an Error (see _run_multi_turn).
        logger.error("[BATCH] No execution model was built, so multi-turn tests will not run")
    elif has_multi_turn:
        from rhesis.backend.app.utils.usage_tracking import stamp_usage_provenance
        from rhesis.backend.app.utils.user_model_utils import ensure_language_model
        from rhesis.penelope import PenelopeAgent

        # Penelope is a separate package and cannot stamp usage provenance itself. The
        # model is already stamped by resolve_model, and ensure_language_model keeps the
        # guarantee if a bare provider string ever reaches here, since PenelopeAgent's
        # own string branch is an unstamped get_model.
        penelope_agent = PenelopeAgent(model=ensure_language_model(ctx.execution_model))
        stamp_usage_provenance(penelope_agent.model, metered=True)

        # Fetch credentials / tokens once before the concurrent fan-out so
        # all coroutines hit a warm cache rather than racing to fetch in parallel.
        await penelope_agent.model.warmup()

    # Create a single MetricEvaluator for the batch (stateless, safe to share).
    evaluator = None
    if ctx.has_metrics:
        from rhesis.backend.metrics.evaluator import MetricEvaluator

        evaluator = MetricEvaluator(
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

    # Snapshot test data before the main pass so recovery rounds can restore it
    # for tests whose data was popped in the finally block of _execute_single_test.
    # Also stored on ctx so execute_tests_as_batch can persist error records for
    # tests that fail without ever writing a DB row.
    test_data_snapshot = dict(ctx.test_data)
    ctx.test_data_snapshot = test_data_snapshot

    from rhesis.backend.jobs.execution.batch.writer import ResultWriter

    ctx.result_writer = ResultWriter(ctx)
    try:
        return await _run_passes(
            ctx, test_ids, semaphore, penelope_agent, evaluator, on_emit, on_test_phase
        )
    finally:
        writer, ctx.result_writer = ctx.result_writer, None
        await writer.close()


async def _run_passes(
    ctx: ExecutionContext,
    test_ids: List[str],
    semaphore: asyncio.Semaphore,
    penelope_agent: Any,
    evaluator: Any,
    on_emit: Any,
    on_test_phase: Any,
) -> List[Dict[str, Any]]:
    """The main pass, then the recovery passes for tests whose failure looks transient."""
    test_data_snapshot = ctx.test_data_snapshot

    # --- Main pass ---
    total = len(test_ids)
    results = await _run_gather(
        ctx,
        test_ids,
        semaphore,
        penelope_agent,
        evaluator,
        progress_base=0,
        progress_total=total,
        on_emit=on_emit,
        on_test_phase=on_test_phase,
    )

    # --- Recovery pass passes ---
    if ctx.recovery_rounds > 0:
        result_map: Dict[str, Dict[str, Any]] = {r["test_id"]: r for r in results}

        for recovery_round in range(ctx.recovery_rounds):
            if ctx.deadline_exceeded:
                break
            retry_ids = [tid for tid in test_ids if _is_retriable_failure(result_map.get(tid, {}))]
            if not retry_ids:
                break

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
                semaphore,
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


async def _run_within_limit(
    ctx: ExecutionContext,
    per_test_limit: asyncio.Timeout,
    test_execution_context: Dict[str, Any],
    *run_args: Any,
) -> Dict[str, Any]:
    """``run_test`` under the test's time limit. Probes read state around live calls only,
    outside that limit."""
    effects = await start_effects(_effects_target(ctx), test_execution_context)
    coro = run_test(ctx, *run_args)
    async with per_test_limit:
        result = await coro
    await finish_effects(effects, result.get("output", {}))
    return result


async def _execute_single_test(
    ctx: ExecutionContext,
    test_id: str,
    semaphore: asyncio.Semaphore,
    penelope_agent: Any = None,
    evaluator: Any = None,
    on_emit: Any = None,
    on_test_phase: Any = None,
) -> Dict[str, Any]:
    """Unified coroutine for both single-turn and multi-turn tests."""
    async with semaphore:
        # Both short-circuits below still report "done": they are terminal
        # for this test, and without it the grid's completed count would
        # never reach total on a run with skipped or unprefetched tests.
        def _report_done() -> None:
            if on_test_phase:
                try:
                    on_test_phase(test_id, TestPhase.DONE)
                except Exception:
                    logger.debug("on_test_phase(done) failed", exc_info=True)

        if test_id in ctx.existing_result_ids:
            logger.info(f"[BATCH] Skipping test {test_id}: result already exists")
            _report_done()
            return {"test_id": test_id, "status": "skipped", "execution_time": 0}

        td = ctx.test_data.get(test_id)
        if not td:
            _report_done()
            return {
                "test_id": test_id,
                "status": "failed",
                "error": "Test data not pre-fetched",
                "execution_time": 0,
            }

        test = td["test"]
        prompt_content = td["prompt_content"]
        expected_response = td["expected_response"]

        is_multi_turn = is_multi_turn_test(test)

        if on_test_phase:
            try:
                on_test_phase(test_id, TestPhase.GENERATING)
            except Exception:
                logger.debug("on_test_phase(generating) failed", exc_info=True)

        test_execution_context = {
            "test_run_id": str(ctx.test_run.id),
            "test_id": test_id,
            "test_configuration_id": str(ctx.test_config.id),
            "repeat_index": ctx.repeat_index,
        }

        start_time = time.monotonic()
        deferred_traces: list = []
        output: Dict[str, Any] = {}
        penelope_metrics: Dict[str, Any] = {}
        metrics_results: Dict[str, Any] = {}

        per_test_limit = asyncio.timeout(ctx.per_test_timeout)
        try:
            # --- Run the test ---
            try:
                result = await _run_within_limit(
                    ctx,
                    per_test_limit,
                    test_execution_context,
                    test,
                    test_id,
                    prompt_content,
                    test_execution_context,
                    is_multi_turn,
                    deferred_traces,
                    penelope_agent,
                )
                output = result.get("output", {})
                penelope_metrics = result.get("penelope_metrics", {})
                deferred_traces = result.get("deferred_traces", deferred_traces)
                # Absent for single-turn tests, which have no evaluation contract concept.
                contract_usable = result.get("contract_usable", True)
                if on_test_phase:
                    try:
                        on_test_phase(test_id, TestPhase.EVALUATING)
                    except Exception:
                        logger.debug("on_test_phase(evaluating) failed", exc_info=True)
            except TimeoutError as e:
                if not per_test_limit.expired():
                    # Raised inside the test after its own retries, not by this limit.
                    logger.error(f"[BATCH] Test {test_id} failed: {e!r}", exc_info=True)
                    failure = _failure_result(test_id, e, (time.monotonic() - start_time) * 1000)
                    failure["error"] = (
                        f"{CALL_TIMEOUT_ERROR}: {e}" if str(e) else CALL_TIMEOUT_ERROR
                    )
                    return failure
                logger.error(f"[BATCH] Test {test_id} timed out after {ctx.per_test_timeout}s")
                return {
                    "test_id": test_id,
                    "status": "failed",
                    "error": per_test_timeout_error(ctx),
                    "execution_time": (time.monotonic() - start_time) * 1000,
                }
            except Exception as e:
                logger.error(f"[BATCH] Test {test_id} failed: {e}", exc_info=True)
                return _failure_result(test_id, e, (time.monotonic() - start_time) * 1000)

            # --- Async metric evaluation ---
            unscoreable, endpoint_failure = _unscoreable_output(
                test_id, output, contract_usable, on_emit
            )
            if unscoreable:
                metrics_results = {}
            elif evaluator and (
                ctx.get_metric_configs_for_test(test_id)
                or (is_multi_turn and ctx.stored_outputs is not None)
            ):
                metrics_results = await evaluate_metrics(
                    ctx,
                    evaluator,
                    test,
                    test_id,
                    output,
                    prompt_content,
                    expected_response,
                    is_multi_turn,
                    penelope_metrics,
                    on_emit=on_emit,
                    deferred_traces=deferred_traces,
                )
            else:
                metrics_results = dict(penelope_metrics)

            execution_time = (time.monotonic() - start_time) * 1000

            # --- Persist result and deferred traces in a thread ---
            try:
                await _save_result(
                    ctx,
                    test_id,
                    test,
                    output,
                    metrics_results,
                    deferred_traces,
                    execution_time,
                    is_multi_turn,
                )
            except Exception as e:
                logger.error(f"[BATCH] Persist failed for {test_id}: {e}", exc_info=True)
                return {
                    "test_id": test_id,
                    "status": "failed",
                    "error": f"Persist failed: {e}",
                    "execution_time": execution_time,
                }

            if endpoint_failure:
                # Persisted as an Error row, so this is not a "failed" test in the sense the
                # recovery pass and _persist_failed_results mean (nothing to retry, nothing
                # left to write). But it is not a success either: reporting it as one made
                # the activity log narrate "succeeded" for a run the endpoint rejected
                # wholesale, which is the opposite of what the reader needs.
                return {
                    "test_id": test_id,
                    "status": "endpoint_error",
                    "error": endpoint_failure["message"],
                    "status_code": endpoint_failure.get("status_code"),
                    "execution_time": execution_time,
                    "metrics": metrics_results,
                }

            return {
                "test_id": test_id,
                "status": "succeeded",
                "execution_time": execution_time,
                "metrics": metrics_results,
            }
        finally:
            ctx.test_data.pop(test_id, None)
            ctx.input_files.pop(test_id, None)
            if on_test_phase:
                try:
                    on_test_phase(test_id, TestPhase.DONE)
                except Exception:
                    logger.debug("on_test_phase(done) failed", exc_info=True)
            deferred_traces.clear()
            output.clear()
            penelope_metrics.clear()
