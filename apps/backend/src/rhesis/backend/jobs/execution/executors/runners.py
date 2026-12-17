"""Running a test and evaluating its output - shared by executors and in-place service."""

import logging
from typing import Any, Callable, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test, runs_as_conversation
from rhesis.backend.app.services.dev_run.effects import (
    ProbeTarget,
    finish_effects,
    probe_target,
    start_effects,
)
from rhesis.backend.app.services.endpoint_report import unreported_targets_of
from rhesis.backend.app.services.metric_scope import metrics_of_test
from rhesis.backend.app.services.run_config import RunConfigKey, run_config_of
from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.app.utils.response_extractor import (
    get_http_error_status_code,
    has_endpoint_failure_in_result,
    is_unfinished_conversation,
)
from rhesis.backend.jobs.execution.evaluation import a_evaluate_test, endpoint_sdk_version
from rhesis.backend.jobs.execution.executors.output_providers import (
    LiveOutput,
    TestOutput,
)
from rhesis.backend.metrics.evaluator import MetricEvaluator

logger = logging.getLogger(__name__)


def _endpoint(db: Session, endpoint_id: str, organization_id: str) -> Optional[Any]:
    """The tested endpoint, for its project, environment and SDK version; None if unreadable."""
    try:
        from rhesis.backend.app import models
        from rhesis.backend.app.utils.query_utils import QueryBuilder

        qb = QueryBuilder(db, models.Endpoint).with_organization_filter(organization_id)
        return qb.query.filter(models.Endpoint.id == endpoint_id).first()
    except Exception as e:
        logger.warning(f"Could not read the endpoint: {e}")
    return None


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


def _effects_target(
    db: Session,
    test_run: Optional[Any],
    endpoint_id: str,
    organization_id: str,
    user_id: Optional[str],
) -> Optional[ProbeTarget]:
    """Where the run's probes are read, or None when it reads none."""
    run_config = run_config_of(test_run) if test_run is not None else {}
    if not run_config.get(RunConfigKey.PROBES.value):
        return None
    endpoint = _endpoint(db, endpoint_id, organization_id)
    project_id = str(endpoint.project_id) if endpoint and endpoint.project_id else None
    environment = endpoint.environment if endpoint else None
    return probe_target(run_config, project_id, environment, organization_id, user_id)


def evaluator_for(
    db: Session,
    endpoint: Optional[Any],
    organization_id: str,
    user_id: Optional[str],
    evaluation_model: Any,
) -> MetricEvaluator:
    """The evaluator a test's metrics run in: the run's judge, and the tested endpoint's
    connector for SDK metrics."""
    from rhesis.backend.app.utils.user_model_utils import text_model_for

    project_id = str(endpoint.project_id) if endpoint and endpoint.project_id else None
    return MetricEvaluator(
        model=evaluation_model,
        text_model=text_model_for(db, user_id, evaluation_model),
        db=db,
        organization_id=organization_id,
        connector_metric_sender=_build_connector_metric_sender(
            project_id, endpoint.environment if endpoint else None, organization_id
        ),
        require_model=True,
        unreported_targets=unreported_targets_of(db, endpoint.id, organization_id)
        if endpoint
        else {},
    )


def _signal_conversation_complete(
    output: Dict[str, Any], project_id: str, organization_id: str
) -> None:
    """Evaluate the conversation's trace metrics now, without the production debounce."""
    trace_id = output.get("trace_id")
    if not trace_id:
        return
    try:
        from rhesis.backend.app.services.telemetry.trace_metrics_cache import (
            signal_conversation_complete,
        )

        signal_conversation_complete(trace_id, project_id, organization_id)
    except Exception as e:
        logger.warning(f"Failed to signal conversation complete for trace {trace_id}: {e}")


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
        output_provider: Optional[LiveOutput] = None,
        on_test_phase: Optional[Callable[[str, TestPhase], None]] = None,
    ) -> Tuple[float, Dict[str, Any], Dict[str, Any]]:
        """Returns ``(execution_time_ms, test_output, metrics_results)``.

        ``execution_model`` is Penelope's, ``evaluation_model`` the judges'. Without an
        ``output_provider`` the test runs live. ``on_test_phase`` is fired with "evaluating"
        once the output is in, whether or not metrics run.
        """
        test_id = str(test.id)
        effects = None
        if output_provider is None:
            output_provider = LiveOutput(model=execution_model, evaluation_model=evaluation_model)
            # Probes read state around live calls only; a re-score replays a stored output.
            target = _effects_target(db, test_run, endpoint_id, organization_id, user_id)
            effects = await start_effects(target, test_execution_context)

        output = await output_provider.get_output(
            db=db,
            test=test,
            endpoint_id=endpoint_id,
            organization_id=organization_id,
            user_id=user_id,
            test_execution_context=test_execution_context,
        )
        await finish_effects(effects, output.response)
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

        endpoint = _endpoint(db, endpoint_id, organization_id)
        project_id = str(endpoint.project_id) if endpoint and endpoint.project_id else None
        if runs_as_conversation(test) and project_id:
            _signal_conversation_complete(result, project_id, organization_id)
        metrics = metrics_of_test(test, db, organization_id, user_id, test_set, test_run)
        if not metrics:
            return execution_time, result, {}
        evaluator = evaluator_for(db, endpoint, organization_id, user_id, evaluation_model)
        try:
            metrics_results = await a_evaluate_test(
                evaluator,
                metrics,
                test,
                result,
                organization_id=organization_id,
                project_id=project_id,
                user_id=user_id,
                in_run=bool(test_execution_context),
                sdk_version=endpoint_sdk_version(endpoint),
            )
        except Exception as e:
            logger.warning(f"Error evaluating metrics for test {test_id}: {e}")
            metrics_results = {}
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
