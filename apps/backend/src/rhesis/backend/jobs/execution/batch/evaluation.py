"""Scoring a test's output. The test's type decides the trace and what is expected of it."""

import asyncio
import dataclasses
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.services.invokers.tracing import DeferredTraceData
from rhesis.backend.app.utils.garak_nul_escape import decode_notes
from rhesis.backend.app.utils.response_extractor import normalize_context_to_list
from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.execution.batch.invocation import TestOutput
from rhesis.backend.jobs.execution.constants import PENELOPE_EVALUATED_METRICS
from rhesis.backend.jobs.execution.evaluation import (
    conversation_expectations,
    conversation_trace,
    response_trace,
    stored_contract_for_rescore,
    with_default_goal_metric,
)
from rhesis.backend.jobs.execution.modes import is_multi_turn_test
from rhesis.backend.metrics.applicability import expected_tool_calls

logger = logging.getLogger(__name__)


def has_metrics_to_score(ctx: ExecutionContext, test: Test, test_id: str) -> bool:
    """Whether scoring the test would call a metric. A re-scored conversation always has one:
    its goal, which Penelope judged in the original run."""
    if ctx.get_metric_configs_for_test(test_id):
        return True
    return ctx.stored_outputs is not None and is_multi_turn_test(test)


async def score(
    ctx: ExecutionContext,
    evaluator: Any,
    test: Test,
    test_id: str,
    output: TestOutput,
    prompt_content: str = "",
    expected_response: str = "",
    on_emit: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """The test's metric results: those that came with its output, and the rest scored now.

    Nothing is scored when the output can't be. A failure is logged and leaves the results
    that came with the output. Metrics aren't narrated one by one: at 4 to 7 per test that
    made tens of thousands of activity rows for a large run.
    """
    if not output.scoreable:
        return {}
    results = dict(output.metrics)
    if evaluator is None or not has_metrics_to_score(ctx, test, test_id):
        return results
    try:
        configs, contract = _configs_and_contract(ctx, test, test_id, output)
        if not configs:
            return results
        if is_multi_turn_test(test):
            trace, expectations = await _conversation_inputs(ctx, test, output, contract)
        else:
            trace, expectations = _response_inputs(
                ctx, test, output, prompt_content, expected_response
            )
        # A conversation with no turns leaves nothing to evaluate.
        if trace is not None:
            results.update(await evaluator.a_evaluate(configs, trace, expectations))
    except Exception as e:
        logger.error(f"[BATCH] Metric eval failed for {test_id}: {e}", exc_info=True)
        if on_emit:
            on_emit(f"  Metric evaluation failed: {e}")
    return results


def _configs_and_contract(
    ctx: ExecutionContext, test: Test, test_id: str, output: TestOutput
) -> Tuple[List[Any], Optional[Dict[str, Any]]]:
    """The metrics to score, and the contract a conversation is judged by. The evaluator
    leaves out the metrics that don't apply to the test."""
    configs = list(ctx.get_metric_configs_for_test(test_id))
    contract = output.contract
    if is_multi_turn_test(test):
        if ctx.stored_outputs is None:
            configs = [c for c in configs if c.class_name not in PENELOPE_EVALUATED_METRICS]
        else:
            # Penelope isn't running, so score the goal as it would.
            usable, contract = stored_contract_for_rescore(test, output.response)
            if not usable:
                return [], None
            configs = with_default_goal_metric(configs)
    return _inject_probe_notes(configs, decode_notes(test.test_metadata)), contract


def _endpoint_project(ctx: ExecutionContext) -> Optional[str]:
    return str(ctx.endpoint.project_id) if ctx.endpoint.project_id else None


def _unsaved_spans(output: TestOutput) -> List[Any]:
    """The output's spans, which metrics that read the trace see before they are saved."""
    return [
        span
        for trace in output.traces
        if isinstance(trace, DeferredTraceData)
        for span in trace.spans
    ]


async def _conversation_inputs(
    ctx: ExecutionContext, test: Test, output: TestOutput, contract: Optional[Dict[str, Any]]
) -> Tuple[Any, Any]:
    config = test.test_configuration or {}
    # Reads the database, so off the event loop.
    trace = await asyncio.to_thread(
        conversation_trace,
        output.response,
        ctx.organization_id,
        _endpoint_project(ctx),
        ctx.user_id,
        _unsaved_spans(output),
    )
    return trace, conversation_expectations(config, config.get("instructions") or "", contract)


def _response_inputs(
    ctx: ExecutionContext,
    test: Test,
    output: TestOutput,
    prompt_content: str,
    expected_response: str,
) -> Tuple[Any, Any]:
    from rhesis.backend.app.services.telemetry.evaluation_trace import evaluation_trace_loader
    from rhesis.sdk.metrics import Expectations

    trace = response_trace(
        prompt_content,
        output.response,
        normalize_context_to_list(output.response.get("context")),
        evaluation_trace_loader(
            output.response,
            ctx.organization_id,
            _endpoint_project(ctx),
            ctx.user_id,
            _unsaved_spans(output),
        ),
    )
    return trace, Expectations(
        # A test with no expected response has none to compare with, not an empty one.
        response=expected_response or None,
        tool_calls=expected_tool_calls(test.test_configuration),
    )


def _inject_probe_notes(metric_configs: list, probe_notes: Optional[Dict[str, Any]]) -> list:
    """
    Return a copy of metric_configs with probe_notes merged into the parameters
    of any Garak metric that is registered as requiring probe context.

    Only injects when probe_notes is non-empty, and never overwrites an existing
    probe_notes value already present in MetricConfig.parameters (non-destructive).
    Returns the original list unchanged when there is nothing to inject.
    """
    if not probe_notes:
        return metric_configs

    from rhesis.sdk.metrics.providers.garak.registry import is_context_required

    result = []
    for config in metric_configs:
        evaluation_prompt = getattr(config, "evaluation_prompt", None)
        if evaluation_prompt and is_context_required(evaluation_prompt):
            existing_params = config.parameters or {}
            if "probe_notes" not in existing_params:
                updated_params = {**existing_params, "probe_notes": probe_notes}
                config = dataclasses.replace(config, parameters=updated_params)
        result.append(config)
    return result
