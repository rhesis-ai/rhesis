"""Running a test and evaluating its output - shared by executors and in-place service."""

import logging
from typing import Any, Callable, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test, runs_as_conversation
from rhesis.backend.app.services.endpoint_report import unreported_targets_of
from rhesis.backend.app.services.telemetry.evaluation_trace import evaluation_trace_loader
from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.app.utils.response_extractor import (
    get_http_error_status_code,
    has_endpoint_failure_in_result,
    is_unfinished_conversation,
    normalize_context_to_list,
)
from rhesis.backend.jobs.execution.constants import PENELOPE_EVALUATED_METRICS
from rhesis.backend.jobs.execution.conversation import first_turn
from rhesis.backend.jobs.execution.evaluation import (
    evaluate_multi_turn_metrics,
    evaluate_single_turn_metrics,
)
from rhesis.backend.jobs.execution.executors.data import get_test_metrics
from rhesis.backend.jobs.execution.executors.metrics import prepare_metric_configs
from rhesis.backend.jobs.execution.executors.output_providers import (
    LiveOutput,
    OutputProvider,
    TestOutput,
)
from rhesis.backend.metrics.applicability import expected_tool_calls
from rhesis.backend.metrics.evaluator import MetricEvaluator

logger = logging.getLogger(__name__)


def _get_endpoint_routing(
    db: Session,
    endpoint_id: str,
    organization_id: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Look up project_id and environment from an endpoint."""
    try:
        from rhesis.backend.app import models
        from rhesis.backend.app.utils.query_utils import QueryBuilder

        qb = QueryBuilder(db, models.Endpoint).with_organization_filter(organization_id)
        endpoint = qb.query.filter(models.Endpoint.id == endpoint_id).first()
        if endpoint:
            project_id = str(endpoint.project_id) if endpoint.project_id else None
            return project_id, endpoint.environment
    except Exception as e:
        logger.warning(f"Could not resolve endpoint routing: {e}")
    return None, None


def _build_connector_metric_sender(
    project_id: Optional[str],
    environment: Optional[str],
    organization_id: Optional[str] = None,
):
    """Build an async callable that dispatches connector metrics via WebSocket RPC.

    Routing priority per metric call:

    1. **Project-scoped** (``ws:routing:{project_id}:{environment}``) when both
       ``project_id`` and ``environment`` are available.  Falls back to (2) on
       ``sdk_disconnected`` (e.g. the metric's connector runs in another
       environment).
    2. **Org-scoped** (``ws:metric:{organization_id}:{metric_name}``) when an
       ``organization_id`` is available.  Every connector that registers a
       ``@metric`` writes this route.

    Returns ``None`` when neither routing path is available, telling the
    evaluator to skip connector metrics.
    """
    if not (project_id and environment) and not organization_id:
        return None

    async def _send(metric_run_id, metric_name, inputs):
        from rhesis.backend.app.services.connector.rpc_client import get_rpc_client

        rpc = await get_rpc_client()

        if project_id and environment:
            result = await rpc.send_and_await_metric_result(
                project_id=project_id,
                environment=environment,
                metric_run_id=metric_run_id,
                metric_name=metric_name,
                inputs=inputs,
                timeout=30.0,
            )
            if result.get("error") != "sdk_disconnected" or not organization_id:
                return result
            logger.info(
                f"No project route for {project_id}:{environment}; "
                f"falling back to org-scoped dispatch for metric '{metric_name}'"
            )

        assert organization_id is not None
        return await rpc.send_and_await_metric_by_org(
            organization_id=organization_id,
            metric_run_id=metric_run_id,
            metric_name=metric_name,
            inputs=inputs,
            timeout=30.0,
        )

    return _send


def _signal_penelope_conversation_complete(
    db: Session,
    penelope_trace: Dict[str, Any],
    project_id: str,
    organization_id: str,
    endpoint_id: Optional[str] = None,
) -> None:
    """Signal that a Penelope multi-turn conversation is finished.

    Extracts the conversation_id from the Penelope trace, resolves the
    corresponding trace_id, and dispatches an immediate conversation-level
    trace metrics evaluation (bypassing the production debounce timeout).
    """
    conversation_id = None
    for turn in penelope_trace.get("conversation_summary", []):
        if turn.get("conversation_id"):
            conversation_id = turn["conversation_id"]
            break

    if not conversation_id:
        return

    try:
        from rhesis.backend.app.crud.telemetry import get_trace_id_for_conversation
        from rhesis.backend.app.services.telemetry.trace_metrics_cache import (
            signal_conversation_complete,
        )

        trace_id = get_trace_id_for_conversation(
            db, conversation_id, project_id, organization_id, endpoint_id=endpoint_id
        )
        if not trace_id:
            return

        signal_conversation_complete(trace_id, project_id, organization_id)
        logger.info(
            f"[MultiTurnRunner] Signaled conversation complete "
            f"for trace {trace_id} (conversation_id={conversation_id})"
        )
    except Exception as e:
        logger.warning(
            f"[MultiTurnRunner] Failed to signal conversation complete "
            f"for conversation_id={conversation_id}: {e}"
        )


class TestRunner:
    """Runs a test and evaluates what it produced. Shared by the sequential executor (which
    stores the result) and in-place execution (which doesn't)."""

    __test__ = False

    async def run(
        self,
        db: Session,
        test: Test,
        endpoint_id: str,
        organization_id: str,
        user_id: Optional[str] = None,
        execution_model: Optional[Any] = None,
        evaluation_model: Optional[Any] = None,
        evaluate_metrics: bool = True,
        test_execution_context: Optional[Dict[str, str]] = None,
        test_set: Optional[Any] = None,
        test_run: Optional[Any] = None,
        output_provider: Optional[OutputProvider] = None,
        on_test_phase: Optional[Callable[[str, TestPhase], None]] = None,
    ) -> Tuple[float, Dict[str, Any], Dict[str, Any]]:
        """Returns ``(execution_time_ms, test_output, metrics_results)``.

        ``execution_model`` is Penelope's, ``evaluation_model`` the judges'. Without an
        ``output_provider`` the test runs live. ``on_test_phase`` is fired with "evaluating"
        once the output is in, whether or not metrics run.
        """
        test_id = str(test.id)
        if output_provider is None:
            output_provider = LiveOutput(model=execution_model, evaluation_model=evaluation_model)

        output = await output_provider.get_output(
            db=db,
            test=test,
            endpoint_id=endpoint_id,
            organization_id=organization_id,
            user_id=user_id,
            test_execution_context=test_execution_context,
            test_id=test_id,
        )
        execution_time = output.execution_time
        result = output.response

        if on_test_phase:
            try:
                on_test_phase(test_id, TestPhase.EVALUATING)
            except Exception:
                logger.debug("on_test_phase(evaluating) failed", exc_info=True)

        if _unscoreable(test_id, output):
            return execution_time, result, {}
        if not evaluate_metrics:
            return execution_time, result, {}

        ep_project_id, ep_environment = _get_endpoint_routing(db, endpoint_id, organization_id)
        unreported = unreported_targets_of(db, endpoint_id, organization_id)
        if not runs_as_conversation(test):
            metrics_results = _evaluate_response(
                db,
                test,
                result,
                organization_id,
                user_id,
                evaluation_model,
                test_set,
                test_run,
                ep_project_id,
                ep_environment,
                unreported,
            )
            return execution_time, result, metrics_results

        if output.source == "live" and ep_project_id:
            _signal_penelope_conversation_complete(
                db, result, ep_project_id, organization_id, endpoint_id
            )
        # Penelope judged the goal during the run; otherwise it is judged here.
        penelope_judged = output.source == "live" and test.simulate
        metrics_results = dict(output.metrics)
        metrics_results.update(
            evaluate_multi_turn_metrics(
                stored_output=result,
                test=test,
                db=db,
                organization_id=organization_id,
                user_id=user_id,
                model=evaluation_model,
                test_set=test_set,
                test_run=test_run,
                exclude_class_names=PENELOPE_EVALUATED_METRICS if penelope_judged else None,
                project_id=ep_project_id,
                environment=ep_environment,
                score_goal=not penelope_judged and bool(test.goal),
                unreported_targets=unreported,
            )
        )
        return execution_time, result, metrics_results


def _unscoreable(test_id: str, output: TestOutput) -> bool:
    """Whether the output must be stored without metrics: the result is then an Error."""
    if not output.scoreable:
        logger.info("Test %s reported as Error: %s", test_id, output.response.get("error"))
        return True
    if has_endpoint_failure_in_result(output.response):
        status_code = get_http_error_status_code(output.response)
        logger.info(f"Endpoint failure for test {test_id} (status_code={status_code})")
        return True
    if is_unfinished_conversation(output.response):
        logger.info("Test %s reported as Error: Penelope stopped the conversation early", test_id)
        return True
    return False


def _evaluate_response(
    db: Session,
    test: Test,
    result: Dict[str, Any],
    organization_id: str,
    user_id: Optional[str],
    model: Any,
    test_set: Any,
    test_run: Any,
    project_id: Optional[str],
    environment: Optional[str],
    unreported: Any,
) -> Dict[str, Any]:
    """Metrics on a one-turn test's single response."""
    from rhesis.backend.app.utils.user_model_utils import text_model_for

    test_id = str(test.id)
    metrics = get_test_metrics(
        test,
        db,
        organization_id,
        user_id,
        test_set=test_set,
        test_run=test_run,
    )
    metric_configs = prepare_metric_configs(metrics, test_id)
    if not metric_configs:
        return {}

    metrics_evaluator = MetricEvaluator(
        model=model,
        text_model=text_model_for(db, user_id, model),
        db=db,
        organization_id=organization_id,
        connector_metric_sender=_build_connector_metric_sender(
            project_id, environment, organization_id
        ),
        require_model=True,
        unreported_targets=unreported,
    )
    prompt_content, expected_response = first_turn(test)
    return evaluate_single_turn_metrics(
        metrics_evaluator=metrics_evaluator,
        prompt_content=prompt_content,
        expected_response=expected_response,
        expected_tool_calls=expected_tool_calls(test.test_configuration),
        context=normalize_context_to_list(result.get("context")),
        result=result,
        metrics=metric_configs,
        test_id=test_id,
        trace_loader=evaluation_trace_loader(result, organization_id, project_id, user_id),
    )
