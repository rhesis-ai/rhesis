"""Getting a test's output: an endpoint call, a conversation, or a stored output replayed.

``get_output`` is the one step of a test that depends on its type. Every form returns a
``TestOutput``, which also says whether it can be scored.
"""

import asyncio
import copy
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional
from uuid import UUID

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.services.invokers.tracing import pop_deferred_trace
from rhesis.backend.app.services.test_interpretation import (
    ContractResolution,
    resolve_multi_turn_contract,
    unusable_contract_error,
)
from rhesis.backend.app.usage_attribution import with_usage_attribution
from rhesis.backend.app.utils.response_extractor import (
    as_response_dict,
    has_endpoint_failure_in_result,
    is_unfinished_conversation,
    summarize_endpoint_failure,
)
from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.execution.constants import NO_EXECUTION_MODEL_ERROR
from rhesis.backend.jobs.execution.modes import is_multi_turn_test

logger = logging.getLogger(__name__)


@dataclass
class TestOutput:
    """What a test produced, however it was obtained."""

    # Stops pytest from collecting this class.
    __test__ = False

    #: The endpoint's mapped response, or Penelope's record of the conversation.
    response: Dict[str, Any]
    #: Scored while getting the output: the goal, which Penelope judges to know when to stop.
    metrics: Dict[str, Any] = field(default_factory=dict)
    #: What the conversation is judged by, for the metrics that read it.
    contract: Optional[Dict[str, Any]] = None
    #: The invocations' traces, not saved yet.
    traces: List[Any] = field(default_factory=list)
    #: Milliseconds it took to get the output; 0 for a stored one.
    execution_time: float = 0
    #: False when a verdict on it would be about a test that never properly ran.
    scoreable: bool = True
    #: The endpoint's rejection, when that is why it can't be scored.
    endpoint_failure: Optional[Dict[str, Any]] = None


# ---------------------------------------------------------------------------
# Before the endpoint is called
# ---------------------------------------------------------------------------


def _needs_contract(ctx: ExecutionContext, test: Test, test_id: str) -> bool:
    # One that came back unusable is resolved again on the next trial: the model may
    # only have been unreachable.
    resolved = ctx.contracts.get(test_id)
    return is_multi_turn_test(test) and not (resolved and resolved.usable)


def _needs_files(ctx: ExecutionContext, test_id: str) -> bool:
    if test_id in ctx.input_files:
        return False
    return ctx.tests_with_files is None or test_id in ctx.tests_with_files


def needs_preparation(ctx: ExecutionContext, test: Test, test_id: str) -> bool:
    """Whether ``prepare_test`` has anything to do. A re-score calls no endpoint, and a
    conversation can't run without an execution model."""
    if ctx.stored_outputs is not None:
        return False
    if is_multi_turn_test(test) and ctx.execution_model is None:
        return False
    return _needs_contract(ctx, test, test_id) or _needs_files(ctx, test_id)


async def prepare_test(ctx: ExecutionContext, test: Test, test_id: str) -> None:
    """Load the test's files and evaluation contract onto ``ctx``, where trials and the
    recovery round find them again.

    Started before the test has its endpoint slot, since interpreting a contract is a model
    call. Each read has a session of its own: the run's is closed by now.
    """
    if _needs_contract(ctx, test, test_id):
        resolution = await _in_preparation_pool(ctx, _resolve_contract, test_id)
        ctx.contracts[test_id] = resolution
        if not resolution.usable:
            return
    if _needs_files(ctx, test_id):
        ctx.input_files[test_id] = await _in_preparation_pool(ctx, _load_files, test_id)


async def _in_preparation_pool(
    ctx: ExecutionContext, read: Callable[[ExecutionContext, str], Any], test_id: str
) -> Any:
    return await asyncio.get_running_loop().run_in_executor(
        ctx.preparation_pool, with_usage_attribution(read), ctx, test_id
    )


def _session(ctx: ExecutionContext) -> Any:
    from rhesis.backend.app.database import get_db_with_tenant_variables

    return get_db_with_tenant_variables(
        ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
    )


def _load_files(ctx: ExecutionContext, test_id: str) -> List[Any]:
    from rhesis.backend.app.services.endpoint.files import load_test_files

    try:
        with _session(ctx) as db:
            return load_test_files(db, test_id, ctx.organization_id)
    except Exception as e:
        logger.warning(f"[BATCH] Failed to load input files for {test_id}: {e}")
        return []


def _resolve_contract(ctx: ExecutionContext, test_id: str) -> ContractResolution:
    """Read the test again and resolve its contract: the one in ``ctx.test_data`` belongs to
    a closed session, and a fresh interpretation is stored on the row."""
    from rhesis.backend.app.utils.crud_utils import get_item_detail
    from rhesis.backend.app.utils.query_utils import include

    try:
        with _session(ctx) as db:
            test = get_item_detail(
                db,
                Test,
                UUID(test_id),
                ctx.organization_id,
                ctx.user_id,
                related_fields=(
                    include(Test.requirement),
                    include(Test.category),
                    include(Test.topic),
                ),
                # The interpretation reads none of the tags or comment/task/file counts.
                derived_fields=False,
            )
            if test is None:
                return ContractResolution(None, False, "The test no longer exists.")
            return resolve_multi_turn_contract(
                db, test, ctx.user_id, ctx.evaluation_text_model or ctx.evaluation_model
            )
    except Exception as e:
        logger.warning(f"[BATCH] Failed to resolve evaluation contract for {test_id}: {e}")
        return ContractResolution(None, False, f"Resolving its evaluation contract failed: {e}")


# ---------------------------------------------------------------------------
# The output
# ---------------------------------------------------------------------------


async def get_output(
    ctx: ExecutionContext,
    test: Test,
    test_id: str,
    prompt_content: str = "",
    test_execution_context: Optional[Dict[str, Any]] = None,
    penelope_agent: Any = None,
) -> TestOutput:
    """Run the test, or replay what it produced in the run being re-scored."""
    if ctx.stored_outputs is not None:
        return _judge_scoreable(_replay(ctx, test_id))

    started = time.monotonic()
    if is_multi_turn_test(test):
        output = await _simulate(ctx, test, test_id, test_execution_context, penelope_agent)
    else:
        output = await _call_endpoint(ctx, test, test_id, prompt_content, test_execution_context)
    output.execution_time = (time.monotonic() - started) * 1000
    return _judge_scoreable(output)


def _judge_scoreable(output: TestOutput) -> TestOutput:
    """Mark an output no metric may judge: an endpoint's rejection, or a conversation that
    stopped early."""
    if not output.scoreable:
        return output
    if has_endpoint_failure_in_result(output.response):
        output.scoreable = False
        output.endpoint_failure = summarize_endpoint_failure(output.response)
    elif is_unfinished_conversation(output.response):
        output.scoreable = False
    return output


def _replay(ctx: ExecutionContext, test_id: str) -> TestOutput:
    stored = ctx.stored_outputs.get(test_id) if ctx.stored_outputs else None
    if stored is None:
        raise ValueError(f"No stored output for test {test_id} in run {ctx.reference_test_run_id}")
    # Copied: scoring may record a discard reason on it, and a recovery round must
    # replay the original.
    return TestOutput(response=copy.deepcopy(stored))


def _run_parameters(ctx: ExecutionContext) -> Dict[str, Any]:
    attributes = (ctx.test_run.attributes if ctx.test_run else None) or {}
    return attributes.get("parameters") or {}


def _not_run(error: str) -> TestOutput:
    return TestOutput(response={"status": "error", "error": error}, scoreable=False)


async def _simulate(
    ctx: ExecutionContext,
    test: Test,
    test_id: str,
    test_execution_context: Optional[Dict[str, Any]],
    penelope_agent: Any,
) -> TestOutput:
    """Penelope's conversation with the endpoint."""
    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

    if penelope_agent is None:
        return _not_run(NO_EXECUTION_MODEL_ERROR)
    resolution = ctx.contracts[test_id]
    # Checked first, so a test no verdict could be trusted on costs no endpoint or judge call.
    if not resolution.usable:
        logger.info(f"[BATCH] Not running test {test_id}: its evaluation contract is not usable")
        return _not_run(unusable_contract_error(resolution.reason))

    config = test.test_configuration or {}
    target = BackendEndpointTarget(
        endpoint_id=str(ctx.endpoint.id),
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        project_id=ctx.project_id,
        test_execution_context=test_execution_context,
        endpoint=ctx.endpoint,
        invoke_max_attempts=ctx.invoke_max_attempts,
        invoke_retry_min_wait=ctx.invoke_retry_min_wait,
        invoke_retry_max_wait=ctx.invoke_retry_max_wait,
        params=_run_parameters(ctx),
        test_parameters=test.test_parameters or {},
    )
    try:
        result = await penelope_agent.a_execute_test(
            target=target,
            goal=config.get("goal"),
            instructions=config.get("instructions"),
            scenario=config.get("scenario"),
            restrictions=config.get("restrictions"),
            context=config.get("context"),
            max_turns=config.get("max_turns") or 10,
            min_turns=config.get("min_turns"),
            files=ctx.input_files.get(test_id) or None,
            contract=resolution.contract,
        )
    finally:
        # Also when the conversation is stopped. A retry stopped before its first answer keeps
        # the traces of the attempt before it.
        if target._deferred_traces:
            ctx.unsaved_traces[test_id] = target._deferred_traces

    conversation = result.model_dump(mode="json")
    metrics = conversation.pop("metrics", {})
    # Same key single-turn results use, so the run-level lookup finds both.
    if target.reported_version_info:
        conversation["version_info"] = target.reported_version_info
    # Where the conversation's spans are, so metrics and re-scores read them.
    if target.conversation_trace_id:
        conversation["trace_id"] = target.conversation_trace_id
    return TestOutput(
        response=conversation,
        metrics=metrics,
        contract=resolution.contract,
        traces=list(target._deferred_traces),
    )


async def _call_endpoint(
    ctx: ExecutionContext,
    test: Test,
    test_id: str,
    prompt_content: str,
    test_execution_context: Optional[Dict[str, Any]],
) -> TestOutput:
    """The endpoint's answer to the test's prompt."""
    from rhesis.backend.app.dependencies import get_endpoint_service
    from rhesis.backend.app.services.endpoint.result_processing import process_endpoint_result
    from rhesis.backend.app.services.invokers.common.errors import EndpointInvocationError
    from rhesis.backend.jobs.execution.batch.retry import invoke_with_retry

    input_data: Dict[str, Any] = {"input": prompt_content}
    params = _run_parameters(ctx)
    if params:
        input_data["experiment_parameters"] = params
        input_data["params"] = params
    if test.test_parameters:
        input_data["test_parameters"] = test.test_parameters
    if ctx.input_files.get(test_id):
        input_data["files"] = ctx.input_files[test_id]

    endpoint_service = get_endpoint_service()

    async def _invoke():
        return await endpoint_service.invoke_endpoint(
            db=None,
            endpoint_id=str(ctx.endpoint.id),
            input_data=input_data,
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
            test_execution_context=test_execution_context,
            endpoint=ctx.endpoint,
            deferred_trace=True,
        )

    try:
        result = await invoke_with_retry(
            _invoke,
            max_attempts=ctx.invoke_max_attempts,
            min_wait=ctx.invoke_retry_min_wait,
            max_wait=ctx.invoke_retry_max_wait,
            label=f"single_turn[{test_id[:8]}]",
        )
    except EndpointInvocationError as e:
        # The endpoint's rejection is a result: saved like any other, it keeps the status
        # code, the reason and the response body. A temporary failure propagates while a
        # recovery round may still get an answer.
        if e.error_response is None or (e.transient and ctx.rounds_left > 0):
            _keep_trace(ctx, test_id, e.error_response)
            raise
        result = e.error_response

    # Before normalizing: model_dump() on an ErrorResponse turns the trace dataclass into a
    # plain dict, which can't be saved.
    traces = _keep_trace(ctx, test_id, result)
    return TestOutput(
        response=process_endpoint_result(as_response_dict(result)),
        traces=traces,
    )


def _keep_trace(ctx: ExecutionContext, test_id: str, result: Any) -> List[Any]:
    """Take the call's trace off *result*, and keep it in case the test is stopped."""
    trace = pop_deferred_trace(result)
    if not trace:
        return []
    ctx.unsaved_traces[test_id] = [trace]
    return [trace]
