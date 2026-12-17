"""One play: a test's conversation with the endpoint, judged on its trace, then written.

A play is one test at one repeat. Everything it reads was pre-fetched into the run's
``ExecutionContext``; the few lookups left (input files, the evaluation contract) open a
short session of their own.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.services.dev_run.effects import (
    ProbeTarget,
    finish_effects,
    probe_target,
    start_effects,
)
from rhesis.backend.app.services.invokers.tracing import DeferredTraceData
from rhesis.backend.app.services.run_config import run_config_of, run_parameters
from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.app.utils.response_extractor import summarize_endpoint_failure
from rhesis.backend.jobs.execution.conversation import ContractResolution, Conversation
from rhesis.backend.jobs.execution.engine.context import ExecutionContext, per_test_timeout_error
from rhesis.backend.jobs.execution.evaluation import (
    a_evaluate_test,
    endpoint_sdk_version,
    unscoreable,
)
from rhesis.backend.jobs.execution.shared import CALL_TIMEOUT_ERROR
from rhesis.sdk.models.base import ModelCallRefused

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Play:
    """One test at one repeat."""

    test_id: str
    repeat_index: int = 0

    @property
    def key(self) -> tuple:
        return (self.test_id, self.repeat_index)


def report_phase(on_test_phase: Any, test_id: str, phase: TestPhase) -> None:
    """Tell the live grid a test moved on; never what stops the play."""
    if on_test_phase:
        try:
            on_test_phase(test_id, phase)
        except Exception:
            logger.debug(f"on_test_phase({phase}) failed", exc_info=True)


def failure_result(play: Play, exc: BaseException, execution_time: float) -> Dict[str, Any]:
    """A play's failure, keeping whatever the invoker classified.

    ``str(exc)`` alone loses the status code and error category, which the error row and the
    recovery pass need to tell an endpoint's rejection from a transient failure.
    """
    failure: Dict[str, Any] = {
        "test_id": play.test_id,
        "repeat_index": play.repeat_index,
        "status": "failed",
        "error": str(exc),
        "execution_time": execution_time,
        "exception_type": type(exc).__name__,
    }
    # A per-minute limit is transient: the recovery pass may retry it.
    if isinstance(exc, ModelCallRefused) and not getattr(exc, "transient", False):
        failure["refused"] = True
    for key in ("status_code", "error_type", "transient"):
        value = getattr(exc, key, None)
        if value is not None and value != "":
            failure[key] = value
    return failure


def outcome(play: Play, status: str, execution_time: float = 0, **extra: Any) -> Dict[str, Any]:
    return {
        "test_id": play.test_id,
        "repeat_index": play.repeat_index,
        "status": status,
        "execution_time": execution_time,
        **extra,
    }


# ---------------------------------------------------------------------------
# What a play reads on demand
# ---------------------------------------------------------------------------


async def load_input_files_lazy(ctx: ExecutionContext, test_id: str) -> Optional[List]:
    """A test's input file references, loaded once inside the concurrency limit."""
    if test_id in ctx.input_files:
        return ctx.input_files[test_id] or None
    if ctx.tests_with_files is not None and test_id not in ctx.tests_with_files:
        return None

    def _load():
        from rhesis.backend.app.database import get_db_with_tenant_variables
        from rhesis.backend.jobs.execution.executors.data import load_test_files

        with get_db_with_tenant_variables(
            ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
        ) as db:
            return load_test_files(db, test_id)

    try:
        files = await asyncio.to_thread(_load)
        ctx.input_files[test_id] = files
        if files:
            return files
    except Exception as e:
        logger.warning(f"Failed to load input files for {test_id}: {e}")
    return None


async def resolve_contract_lazy(ctx: ExecutionContext, test_id: str) -> ContractResolution:
    """A simulated test's evaluation contract, interpreted at most once for all its repeats."""
    if test_id in ctx.contracts:
        return ctx.contracts[test_id]
    task = ctx.contract_tasks.get(test_id)
    if task is None:
        task = ctx.contract_tasks[test_id] = asyncio.ensure_future(_interpret(ctx, test_id))
    # A cancelled play must not cancel the interpretation its test's other repeats await.
    return await asyncio.shield(task)


async def _interpret(ctx: ExecutionContext, test_id: str) -> ContractResolution:
    """Interpret a stale contract in a session of its own: the prefetched test's has closed,
    so the row is read again fresh. Same rule as ``conversation.resolve_contract``."""
    from uuid import UUID

    def _resolve():
        from rhesis.backend.app.database import get_db_with_tenant_variables
        from rhesis.backend.app.utils.crud_utils import get_item_detail
        from rhesis.backend.app.utils.query_utils import include
        from rhesis.backend.jobs.execution.conversation import resolve_contract

        with get_db_with_tenant_variables(
            ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
        ) as db:
            test = get_item_detail(
                db,
                Test,
                UUID(test_id),
                ctx.organization_id,
                ctx.user_id,
                related_fields=(include(Test.requirement), include(Test.topic)),
            )
            if test is None:
                return ContractResolution(None, False, "The test no longer exists.")
            return resolve_contract(
                db, test, ctx.user_id, ctx.evaluation_text_model or ctx.evaluation_model
            )

    try:
        return await asyncio.to_thread(_resolve)
    except Exception as e:
        logger.warning(f"Failed to resolve evaluation contract for {test_id}: {e}")
        return ContractResolution(None, False, f"Resolving its evaluation contract failed: {e}")


def _effects_target(ctx: ExecutionContext) -> Optional[ProbeTarget]:
    return probe_target(
        run_config_of(ctx.test_run),
        ctx.project_id,
        ctx.endpoint.environment if ctx.endpoint else None,
        ctx.organization_id,
        ctx.user_id,
    )


# ---------------------------------------------------------------------------
# The three steps: converse, judge, write
# ---------------------------------------------------------------------------


@dataclass
class ConversationRun:
    """What a play's conversation produced, with the spans it hasn't written yet."""

    conversation: Conversation
    deferred_traces: list


def execution_context(ctx: ExecutionContext, play: Play) -> Dict[str, Any]:
    """What the endpoint call and its spans are told about the play."""
    return {
        "test_run_id": str(ctx.test_run.id),
        "test_id": play.test_id,
        "repeat_index": play.repeat_index,
    }


async def converse(
    ctx: ExecutionContext, play: Play, test: Test, penelope_agent: Any = None
) -> ConversationRun:
    """The test's conversation with the run's endpoint: its written turns, then Penelope."""
    from rhesis.backend.jobs.execution.conversation import run_conversation
    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

    target = BackendEndpointTarget(
        endpoint=ctx.endpoint,
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        project_id=ctx.project_id,
        test_execution_context=execution_context(ctx, play),
        invoke_max_attempts=ctx.invoke_max_attempts,
        invoke_retry_min_wait=ctx.invoke_retry_min_wait,
        invoke_retry_max_wait=ctx.invoke_retry_max_wait,
        params=run_parameters(ctx.test_run),
        test_parameters=test.test_parameters,
    )
    conversation = await run_conversation(
        test,
        target,
        await load_input_files_lazy(ctx, play.test_id) or [],
        penelope_agent,
        lambda: resolve_contract_lazy(ctx, play.test_id),
    )
    return ConversationRun(conversation, target.deferred_traces)


async def _within_limit(
    ctx: ExecutionContext,
    limit: asyncio.Timeout,
    play: Play,
    test: Test,
    penelope_agent: Any,
) -> ConversationRun:
    """``converse`` under the test's time limit. Probes read state around it, outside."""
    effects = await start_effects(_effects_target(ctx), execution_context(ctx, play))
    async with limit:
        run = await converse(ctx, play, test, penelope_agent)
    await finish_effects(effects, run.conversation.output)
    return run


async def judge(
    ctx: ExecutionContext,
    evaluator: Any,
    test: Test,
    test_id: str,
    run: ConversationRun,
    on_emit: Any = None,
) -> Dict[str, Any]:
    """The test's metrics judged on its trace; none for an output that can't be scored.

    The play's spans aren't written yet, so the trace includes them until they are.
    """
    output, conversation = run.conversation.output, run.conversation
    if unscoreable(test_id, output, conversation.scoreable):
        return {}
    configs = ctx.get_metric_configs_for_test(test_id)
    if evaluator is None or not configs:
        return {}
    unsaved_spans = [
        span
        for deferred in run.deferred_traces
        if isinstance(deferred, DeferredTraceData)
        for span in deferred.spans
    ]
    try:
        return await a_evaluate_test(
            evaluator,
            configs,
            test,
            output,
            organization_id=ctx.organization_id,
            project_id=str(ctx.endpoint.project_id) if ctx.endpoint.project_id else None,
            user_id=ctx.user_id,
            in_run=True,
            sdk_version=endpoint_sdk_version(ctx.endpoint),
            unsaved_spans=unsaved_spans,
            resolved=conversation.contract,
        )
    except Exception as e:
        logger.error(f"Metric evaluation failed for {test_id}: {e}", exc_info=True)
        if on_emit:
            on_emit(f"  Metric evaluation failed: {e}")
        return {}


async def _persist_to_completion(persist: Any, *args: Any) -> None:
    """Run *persist* in a thread and let it finish even if this task is cancelled.

    A cancel (revoke or run deadline) would otherwise return while the thread is still
    writing the row, and the error sweep could then add a second one.
    """
    write = asyncio.ensure_future(asyncio.to_thread(persist, *args))
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        await asyncio.gather(write, return_exceptions=True)
        raise


async def write(ctx: ExecutionContext, *args: Any) -> None:
    """Write a finished play: on the run's writer, else on a session of its own."""
    if ctx.result_writer is not None:
        await ctx.result_writer.save(*args)
        return
    from rhesis.backend.jobs.execution.engine.persist import persist_result

    await _persist_to_completion(persist_result, ctx, *args)


# ---------------------------------------------------------------------------
# The play
# ---------------------------------------------------------------------------


def _timed_out(
    ctx: ExecutionContext, play: Play, limit: asyncio.Timeout, error: TimeoutError, started: float
) -> Dict[str, Any]:
    elapsed = (time.monotonic() - started) * 1000
    if not limit.expired():
        # Raised inside the test after its own retries, not by this limit.
        logger.error(f"Test {play.test_id} failed: {error!r}", exc_info=True)
        failure = failure_result(play, error, elapsed)
        failure["error"] = f"{CALL_TIMEOUT_ERROR}: {error}" if str(error) else CALL_TIMEOUT_ERROR
        return failure
    logger.error(f"Test {play.test_id} timed out after {ctx.per_test_timeout}s")
    return outcome(play, "failed", elapsed, error=per_test_timeout_error(ctx))


async def run_play(
    ctx: ExecutionContext,
    play: Play,
    penelope_agent: Any = None,
    evaluator: Any = None,
    on_emit: Any = None,
    on_test_phase: Any = None,
) -> Dict[str, Any]:
    """Converse, judge and write one play; what happened, for narration and retries.

    Called inside the run's concurrency limit. Every way out reports the test done, so the
    live grid's count reaches the total.
    """
    try:
        if play.key in ctx.existing:
            logger.info(f"Skipping test {play.test_id} repeat {play.repeat_index}: has a result")
            return outcome(play, "skipped")
        data = ctx.test_data.get(play.test_id)
        if not data:
            return outcome(play, "failed", error="Test data not pre-fetched")
        return await _play(
            ctx, play, data["test"], penelope_agent, evaluator, on_emit, on_test_phase
        )
    finally:
        report_phase(on_test_phase, play.test_id, TestPhase.DONE)


async def _play(
    ctx: ExecutionContext,
    play: Play,
    test: Test,
    penelope_agent: Any,
    evaluator: Any,
    on_emit: Any,
    on_test_phase: Any,
) -> Dict[str, Any]:
    report_phase(on_test_phase, play.test_id, TestPhase.GENERATING)
    started = time.monotonic()
    limit = asyncio.timeout(ctx.per_test_timeout)
    try:
        run = await _within_limit(ctx, limit, play, test, penelope_agent)
    except TimeoutError as e:
        return _timed_out(ctx, play, limit, e, started)
    except Exception as e:
        logger.error(f"Test {play.test_id} failed: {e}", exc_info=True)
        return failure_result(play, e, (time.monotonic() - started) * 1000)

    report_phase(on_test_phase, play.test_id, TestPhase.EVALUATING)
    output = run.conversation.output
    endpoint_failure = summarize_endpoint_failure(output)
    if endpoint_failure and on_emit:
        on_emit(f"  {endpoint_failure['summary']}, skipping metrics")
    metrics = await judge(ctx, evaluator, test, play.test_id, run, on_emit)
    elapsed = (time.monotonic() - started) * 1000
    try:
        await write(ctx, play, test, output, metrics, run.deferred_traces)
    except Exception as e:
        logger.error(f"Persist failed for {play.test_id}: {e}", exc_info=True)
        return outcome(play, "failed", elapsed, error=f"Persist failed: {e}")
    finally:
        run.deferred_traces.clear()

    if endpoint_failure:
        # Written as an Error row, so nothing to retry or sweep; but not a success either.
        return outcome(
            play,
            "endpoint_error",
            elapsed,
            error=endpoint_failure["message"],
            status_code=endpoint_failure.get("status_code"),
            metrics=metrics,
        )
    return outcome(play, "succeeded", elapsed, metrics=metrics)
