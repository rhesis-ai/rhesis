"""One play, a test at one repeat: its conversation, judged on its trace, then written. What
it reads was pre-fetched; input files and a stale contract open a short session of their own."""

import asyncio
import logging
import time
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from rhesis.backend.app.error_handlers import public_message
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.quota.enforcement import stream_error_message
from rhesis.backend.app.services.dev_run.effects import (
    ProbeTarget,
    finish_effects,
    probe_target,
    start_effects,
)
from rhesis.backend.app.services.invokers.common.errors import INTERNAL_ERROR_TYPE
from rhesis.backend.app.services.invokers.tracing import DeferredTraceData
from rhesis.backend.app.services.run_config import run_config_of, run_parameters
from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.jobs.execution.conversation import (
    ContractResolution,
    Conversation,
    converse_with_endpoint,
)
from rhesis.backend.jobs.execution.engine.context import ExecutionContext
from rhesis.backend.jobs.execution.engine.limits import per_test_timeout_error
from rhesis.backend.jobs.execution.evaluation import endpoint_sdk_version, judge_test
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


def report_phase(ctx: ExecutionContext, play: "Play", phase: TestPhase) -> None:
    """Tell the live grid a play moved on; never what stops the play."""
    if ctx.on_test_phase:
        try:
            ctx.on_test_phase(play, phase)
        except Exception:
            logger.debug(f"on_test_phase({phase}) failed", exc_info=True)


def outcome(play: Play, status: str, execution_time: float = 0, **extra: Any) -> Dict[str, Any]:
    return {
        "test_id": play.test_id,
        "repeat_index": play.repeat_index,
        "status": status,
        "execution_time": execution_time,
        **extra,
    }


def failure_result(play: Play, exc: BaseException, execution_time: float) -> Dict[str, Any]:
    """A play's failure with what the invoker classified, which the error row and the recovery
    pass need to tell an endpoint's rejection from a transient failure."""
    message = stream_error_message(exc)
    if getattr(exc, "error_type", None) == INTERNAL_ERROR_TYPE:
        message = public_message(500)
    if message != str(exc):
        # The result keeps the message, so the hidden reason is logged here.
        logger.warning("Test %s failed: %s", play.test_id, exc, exc_info=exc)
    failure = outcome(
        play, "failed", execution_time, error=message, exception_type=type(exc).__name__
    )
    # A per-minute limit is transient: the recovery pass may retry it.
    if isinstance(exc, ModelCallRefused) and not getattr(exc, "transient", False):
        failure["refused"] = True
    for key in ("status_code", "error_type", "transient"):
        value = getattr(exc, key, None)
        if value is not None and value != "":
            failure[key] = value
    return failure


# ---------------------------------------------------------------------------
# What a play reads on demand
# ---------------------------------------------------------------------------


async def load_input_files_lazy(ctx: ExecutionContext, test_id: str) -> Optional[List]:
    """A test's input file references, loaded once inside the concurrency limit."""
    if test_id in ctx.input_files:
        return ctx.input_files[test_id] or None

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
        # Not kept: a later repeat tries again, as a failure here may be passing.
        ctx.contract_tasks.pop(test_id, None)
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
    ctx: ExecutionContext, play: Play, test: Test, limit: Optional[asyncio.Timeout] = None
) -> ConversationRun:
    """The test's conversation with the run's endpoint under ``limit``: its written turns,
    then Penelope. Probes read state around it, outside the limit."""
    effects = await start_effects(_effects_target(ctx), execution_context(ctx, play))
    async with limit or nullcontext():
        conversation, deferred_traces = await converse_with_endpoint(
            test,
            ctx.endpoint,
            await load_input_files_lazy(ctx, play.test_id) or [],
            ctx.penelope_agent,
            lambda: resolve_contract_lazy(ctx, play.test_id),
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
            project_id=ctx.project_id,
            test_execution_context=execution_context(ctx, play),
            invoke_max_attempts=ctx.invoke_max_attempts,
            invoke_retry_min_wait=ctx.invoke_retry_min_wait,
            invoke_retry_max_wait=ctx.invoke_retry_max_wait,
            params=run_parameters(ctx.test_run),
        )
    await finish_effects(effects, conversation.output.trace_id)
    return ConversationRun(conversation, deferred_traces)


async def judge(ctx: ExecutionContext, play: Play, test: Test, run: ConversationRun) -> Dict:
    """The test's metrics judged on its trace. Its spans aren't written yet, so the trace
    includes them until they are."""

    def _tell(error: Exception) -> None:
        if ctx.on_emit:
            ctx.on_emit(f"  Metric evaluation failed: {error}")

    conversation = run.conversation
    return await judge_test(
        ctx.evaluator,
        ctx.per_test_metric_configs.get(play.test_id, []),
        test,
        conversation.output,
        on_error=_tell,
        organization_id=ctx.organization_id,
        project_id=ctx.project_id,
        user_id=ctx.user_id,
        in_run=True,
        sdk_version=endpoint_sdk_version(ctx.endpoint),
        unsaved_spans=[
            span
            for deferred in run.deferred_traces
            if isinstance(deferred, DeferredTraceData)
            for span in deferred.spans
        ],
        resolved=conversation.contract,
    )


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


async def run_play(ctx: ExecutionContext, play: Play) -> Dict[str, Any]:
    """Converse, judge and write one play, inside the run's concurrency limit. Every way out
    reports the play done, so the live grid's count reaches the total."""
    try:
        if play.key in ctx.existing:
            logger.info(f"Skipping test {play.test_id} repeat {play.repeat_index}: has a result")
            return outcome(play, "skipped")
        test = ctx.test_data.get(play.test_id)
        if test is None:
            return outcome(play, "failed", error="Test data not pre-fetched")
        return await _play(ctx, play, test)
    finally:
        report_phase(ctx, play, TestPhase.DONE)


async def _play(ctx: ExecutionContext, play: Play, test: Test) -> Dict[str, Any]:
    report_phase(ctx, play, TestPhase.GENERATING)
    started = time.monotonic()
    limit = asyncio.timeout(ctx.per_test_timeout)
    try:
        run = await converse(ctx, play, test, limit)
    except TimeoutError as e:
        return _timed_out(ctx, play, limit, e, started)
    except Exception as e:
        logger.error(f"Test {play.test_id} failed: {e}", exc_info=True)
        return failure_result(play, e, (time.monotonic() - started) * 1000)

    report_phase(ctx, play, TestPhase.EVALUATING)
    output = run.conversation.output
    endpoint_failure = output.endpoint_failure()
    if endpoint_failure and ctx.on_emit:
        ctx.on_emit(f"  {output.error.message}, skipping metrics")
    metrics = await judge(ctx, play, test, run)
    elapsed = (time.monotonic() - started) * 1000
    try:
        await ctx.result_writer.save(
            play, test, output, metrics, run.deferred_traces, run.conversation.output_files
        )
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
            error=endpoint_failure.message,
            status_code=endpoint_failure.status_code,
            metrics=metrics,
        )
    return outcome(play, "succeeded", elapsed, metrics=metrics)
