"""
Metric evaluation for batch tests.
"""

import logging
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Sequence

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.services.invokers.tracing import DeferredTraceData
from rhesis.backend.app.utils.response_extractor import (
    get_http_error_status_code,
    has_endpoint_failure_in_result,
)
from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.execution.evaluation import a_evaluate_test, endpoint_sdk_version

if TYPE_CHECKING:
    from rhesis.backend.jobs.execution.executors.output_providers import ContractResolution

logger = logging.getLogger(__name__)


async def evaluate_metrics(
    ctx: ExecutionContext,
    evaluator: Any,
    test: Test,
    test_id: str,
    output: Dict[str, Any],
    on_emit: Optional[Callable[[str], None]] = None,
    deferred_traces: Sequence[Any] = (),
    contract: Optional["ContractResolution"] = None,
) -> Dict[str, Any]:
    """Run async metric evaluation, returning merged results.

    ``deferred_traces`` are this test's invocation spans, not yet written: metrics that read
    the trace see them until they are. ``contract`` is the one the run resolved, if any.
    """
    # A failed invocation is not a model answer; do not score metrics against it.
    if has_endpoint_failure_in_result(output):
        status_code = get_http_error_status_code(output)
        logger.info(
            f"[BATCH] Endpoint failure for test {test_id} "
            f"(status_code={status_code}); skipping metrics"
        )
        return {}

    # No per-metric on_emit narration here: at 4-7 metrics/test this was
    # producing ~28,000 ActivityLogged events (each opening its own DB
    # session) for a single 4,000-test run. The batch-level progress line in
    # runner.py's _tracked already narrates per-test completion.
    unsaved_spans = [
        span
        for deferred in deferred_traces
        if isinstance(deferred, DeferredTraceData)
        for span in deferred.spans
    ]
    try:
        return await a_evaluate_test(
            evaluator,
            ctx.get_metric_configs_for_test(test_id),
            test,
            output,
            organization_id=ctx.organization_id,
            project_id=str(ctx.endpoint.project_id) if ctx.endpoint.project_id else None,
            user_id=ctx.user_id,
            in_run=True,
            sdk_version=endpoint_sdk_version(ctx.endpoint),
            unsaved_spans=unsaved_spans,
            resolved=contract,
        )
    except Exception as e:
        logger.error(f"[BATCH] Metric eval failed for {test_id}: {e}", exc_info=True)
        if on_emit:
            on_emit(f"  Metric evaluation failed: {e}")
        return {}
