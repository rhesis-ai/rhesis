"""Core test execution runners - shared by executors and in-place service."""

import logging
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.services.dev_run.effects import (
    PROBES_KEY,
    ProbeTarget,
    finish_effects,
    probe_target,
    start_effects,
)
from rhesis.backend.app.services.endpoint_report import unreported_targets_of
from rhesis.backend.app.services.evaluation_settings import resolve_project_evaluation_timeout
from rhesis.backend.app.services.telemetry.evaluation_trace import evaluation_trace_loader
from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.app.utils.response_extractor import (
    get_http_error_status_code,
    has_endpoint_failure_in_result,
    is_endpoint_failure,
    is_unfinished_conversation,
    normalize_context_to_list,
)
from rhesis.backend.jobs.execution.constants import PENELOPE_EVALUATED_METRICS
from rhesis.backend.jobs.execution.evaluation import (
    evaluate_multi_turn_metrics,
    evaluate_single_turn_metrics,
)
from rhesis.backend.jobs.execution.executors.output_providers import (
    MultiTurnOutput,
    OutputProvider,
    SingleTurnOutput,
)
from rhesis.backend.metrics.applicability import expected_tool_calls
from rhesis.backend.metrics.evaluator import MetricEvaluator

from .data import get_test_metrics
from .metrics import prepare_metric_configs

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


def _effects_target(
    db: Session,
    test_configuration: Any,
    endpoint_id: str,
    organization_id: str,
    user_id: Optional[str],
) -> Optional[ProbeTarget]:
    """Where the run's probes are read, or None when it reads none."""
    if not (getattr(test_configuration, "attributes", None) or {}).get(PROBES_KEY):
        return None
    project_id, environment = _get_endpoint_routing(db, endpoint_id, organization_id)
    return probe_target(test_configuration, project_id, environment, organization_id, user_id)


class BaseRunner(ABC):
    """
    Abstract base class for test execution runners.

    Defines the contract that all runners must implement. Runners encapsulate
    the core test execution logic that is shared between executors (with DB
    persistence) and in-place service (ephemeral results).
    """

    @abstractmethod
    async def run(
        self,
        db: Session,
        test: Test,
        endpoint_id: str,
        organization_id: str,
        user_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Tuple[float, Dict[str, Any], Dict[str, Any]]:
        """
        Execute test and return results.

        Args:
            db: Database session
            test: Test model instance
            endpoint_id: Endpoint to test
            organization_id: Organization ID
            user_id: User ID (optional)
            **kwargs: Additional runner-specific parameters (e.g., model,
                execution_model, evaluation_model)

        Returns:
            Tuple of (execution_time_ms, test_output, metrics_results)

        Raises:
            Exception: If test execution fails
        """
        pass


class SingleTurnRunner(BaseRunner):
    """
    Core single-turn test execution logic.

    Shared by SingleTurnTestExecutor (with DB persistence) and
    in-place execution service (ephemeral results).
    """

    async def run(
        self,
        db: Session,
        test: Test,
        endpoint_id: str,
        organization_id: str,
        user_id: Optional[str] = None,
        model: Optional[Any] = None,
        prompt_content: str = "",
        expected_response: str = "",
        evaluate_metrics: bool = True,
        test_execution_context: Optional[Dict[str, str]] = None,
        test_set: Optional[Any] = None,
        test_configuration: Optional[Any] = None,
        output_provider: Optional[OutputProvider] = None,
        on_test_phase: Optional[Callable[[str, TestPhase], None]] = None,
    ) -> Tuple[float, Dict[str, Any], Dict[str, Any]]:
        """
        Execute single-turn test.

        Args:
            db: Database session
            test: Test model instance
            prompt_content: Prompt text
            expected_response: Expected response for evaluation
            endpoint_id: Endpoint to test
            organization_id: Organization ID
            user_id: User ID
            model: Optional model override for metric evaluation
            evaluate_metrics: Whether to evaluate metrics
            test_execution_context: Optional dict with test_run_id,
                test_result_id, test_id
            test_set: Optional TestSet model instance for metric override
            test_configuration: Optional TestConfiguration for
                execution-time metric override
            output_provider: Optional OutputProvider to obtain output.
                If None, uses default SingleTurnOutput (live endpoint).
            on_test_phase: Optional (test_id, phase) callback, fired with
                "evaluating" right after output is obtained -- the seam
                between the model call and metric evaluation. Same
                vocabulary as the batch execution path's callback, so the
                grid animation gets a real evaluating boundary for
                sequential runs too.

        Returns:
            Tuple of (execution_time_ms, processed_result, metrics_results)
        """
        test_id = str(test.id)

        # Prepare metrics if evaluation requested
        # Metric resolution priority: execution-time > test set > requirement
        metric_configs = []
        if evaluate_metrics:
            metrics = get_test_metrics(
                test,
                db,
                organization_id,
                user_id,
                test_set=test_set,
                test_configuration=test_configuration,
            )
            metric_configs = prepare_metric_configs(metrics, test_id)
            logger.debug(f"Prepared {len(metric_configs)} metrics for test {test_id}")

        # --- Entity 1: Get output ---
        # Probes read state around live calls only; a re-score replays a stored output.
        effects = None
        if output_provider is None:
            output_provider = SingleTurnOutput(model=model)
            target = _effects_target(db, test_configuration, endpoint_id, organization_id, user_id)
            effects = await start_effects(target, test_execution_context)

        output = await output_provider.get_output(
            db=db,
            endpoint_id=endpoint_id,
            prompt_content=prompt_content,
            organization_id=organization_id,
            user_id=user_id,
            test_execution_context=test_execution_context,
            test_id=test_id,
        )
        await finish_effects(effects, output.response)

        execution_time = output.execution_time
        processed_result = output.response

        # The model has answered; whatever happens next (metrics, or the
        # early-outs below) is post-generation. Fired unconditionally here,
        # matching the batch path's placement -- it doesn't gate on whether
        # metrics actually run, only on generation having finished.
        if on_test_phase:
            try:
                on_test_phase(test_id, TestPhase.EVALUATING)
            except Exception:
                logger.debug("on_test_phase(evaluating) failed", exc_info=True)

        # A failed invocation is not a model answer; skip metrics and leave status Error.
        if is_endpoint_failure(processed_result):
            status_code = get_http_error_status_code(processed_result)
            logger.info(
                f"[SingleTurnRunner] Endpoint failure for test {test_id} "
                f"(status_code={status_code}); skipping metrics"
            )
            return execution_time, processed_result, {}

        # --- Entity 2: Evaluate metrics ---
        metrics_results = {}
        if evaluate_metrics and metric_configs:
            # Extract and normalize context to List[str]
            raw_context = processed_result.get("context") if processed_result else None
            context = normalize_context_to_list(raw_context)

            ep_project_id, ep_environment = _get_endpoint_routing(db, endpoint_id, organization_id)

            evaluation_project_id = (
                test_configuration.project_id
                if test_configuration is not None
                else ep_project_id
            )

            evaluation_timeout = resolve_project_evaluation_timeout(
                db,
                str(evaluation_project_id) if evaluation_project_id else None
            )

            from rhesis.backend.app.utils.user_model_utils import text_model_for

            metrics_evaluator = MetricEvaluator(
                model=model,
                text_model=text_model_for(db, user_id, model),
                db=db,
                organization_id=organization_id,
                connector_metric_sender=_build_connector_metric_sender(
                    ep_project_id, ep_environment, organization_id
                ),
                require_model=True,
                unreported_targets=unreported_targets_of(db, endpoint_id, organization_id),
                evaluation_timeout=evaluation_timeout
            )

            if model:
                logger.debug(f"[SingleTurnRunner] Using model: {model}")

            metrics_results = evaluate_single_turn_metrics(
                metrics_evaluator=metrics_evaluator,
                prompt_content=prompt_content,
                expected_response=expected_response,
                expected_tool_calls=expected_tool_calls(test.test_configuration),
                context=context,
                result=processed_result,
                metrics=metric_configs,
                test_id=test_id,
                trace_loader=evaluation_trace_loader(
                    processed_result, organization_id, ep_project_id, user_id
                ),
            )

        return execution_time, processed_result, metrics_results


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


class MultiTurnRunner(BaseRunner):
    """
    Core multi-turn test execution logic using Penelope.

    Shared by MultiTurnTestExecutor (with DB persistence) and
    in-place execution service (ephemeral results).
    """

    async def run(
        self,
        db: Session,
        test: Test,
        endpoint_id: str,
        organization_id: str,
        user_id: Optional[str] = None,
        execution_model: Optional[Any] = None,
        evaluation_model: Optional[Any] = None,
        test_execution_context: Optional[Dict[str, str]] = None,
        test_set: Optional[Any] = None,
        test_configuration: Optional[Any] = None,
        output_provider: Optional[OutputProvider] = None,
        on_test_phase: Optional[Callable[[str, TestPhase], None]] = None,
    ) -> Tuple[float, Dict[str, Any], Dict[str, Any]]:
        """
        Execute multi-turn test with Penelope.

        Args:
            db: Database session
            test: Test model instance
            endpoint_id: Endpoint to test
            organization_id: Organization ID
            user_id: User ID
            execution_model: Optional model for Penelope (multi-turn execution)
            evaluation_model: Optional model for metric evaluation
            test_execution_context: Optional dict with test_run_id,
                test_result_id, test_id
            test_set: Optional TestSet model instance for metric override
            test_configuration: Optional TestConfiguration for
                execution-time metric override
            output_provider: Optional OutputProvider to obtain output.
                If None, uses default MultiTurnOutput (live Penelope).
            on_test_phase: Optional (test_id, phase) callback, fired with
                "evaluating" right after output is obtained. See
                SingleTurnRunner.run's docstring for why this fires
                unconditionally rather than only when metrics run.

        Returns:
            Tuple of (execution_time_ms, penelope_trace, metrics_results)

        Note:
            When output_provider is None (live execution), multi-turn
            metrics are evaluated by Penelope internally. When a stored
            provider is injected, metrics are evaluated externally via
            evaluate_multi_turn_metrics().
        """
        test_id = str(test.id)

        # --- Entity 1: Get output ---
        effects = None
        if output_provider is None:
            output_provider = MultiTurnOutput(
                model=execution_model, evaluation_model=evaluation_model
            )
            target = _effects_target(db, test_configuration, endpoint_id, organization_id, user_id)
            effects = await start_effects(target, test_execution_context)

        output = await output_provider.get_output(
            db=db,
            test=test,
            endpoint_id=endpoint_id,
            organization_id=organization_id,
            user_id=user_id,
            test_execution_context=test_execution_context,
            test_id=test_id,
        )
        await finish_effects(effects, output.response)

        execution_time = output.execution_time
        penelope_trace = output.response

        if on_test_phase:
            try:
                on_test_phase(test_id, TestPhase.EVALUATING)
            except Exception:
                logger.debug("on_test_phase(evaluating) failed", exc_info=True)

        # First target message failed → no metrics, status Error.
        if has_endpoint_failure_in_result(penelope_trace):
            status_code = get_http_error_status_code(penelope_trace)
            logger.info(
                f"[MultiTurnRunner] Endpoint failure on first target message "
                f"(status_code={status_code}); skipping metrics"
            )
            return execution_time, penelope_trace, {}

        if is_unfinished_conversation(penelope_trace):
            logger.info(
                "[MultiTurnRunner] Test %s reported as Error: Penelope stopped the conversation "
                "early; skipping metrics",
                test.id,
            )
            return execution_time, penelope_trace, {}

        # An unusable evaluation contract means no verdict could be trusted, so the provider
        # didn't run the conversation. Bail before the metric fork below: `metrics` is empty
        # here, which that fork reads as "stored output, evaluate everything externally" --
        # exactly the re-evaluation this run exists to avoid.
        if not output.contract_usable:
            logger.info(
                "[MultiTurnRunner] Test %s reported as Error: evaluation contract was not usable",
                test.id,
            )
            return execution_time, penelope_trace, {}

        # --- Entity 2: Evaluate metrics ---
        ep_project_id, ep_environment = _get_endpoint_routing(db, endpoint_id, organization_id)
        unreported = unreported_targets_of(db, endpoint_id, organization_id)

        if output.source == "live" and ep_project_id:
            _signal_penelope_conversation_complete(
                db, penelope_trace, ep_project_id, organization_id, endpoint_id
            )

        if output.metrics:
            # Live execution: Penelope already evaluated Goal Achievement
            metrics_results = output.metrics

            # Evaluate additional multi-turn metrics from three-tier model
            # (excluding GoalAchievementJudge which Penelope already evaluated)
            additional_metrics = evaluate_multi_turn_metrics(
                stored_output=penelope_trace,
                test=test,
                db=db,
                organization_id=organization_id,
                user_id=user_id,
                model=evaluation_model,
                test_set=test_set,
                test_configuration=test_configuration,
                exclude_class_names=PENELOPE_EVALUATED_METRICS,
                project_id=ep_project_id,
                environment=ep_environment,
                unreported_targets=unreported,
            )
            if additional_metrics:
                metrics_results.update(additional_metrics)
        else:
            # Re-score / trace: evaluate ALL metrics externally
            metrics_results = evaluate_multi_turn_metrics(
                stored_output=penelope_trace,
                test=test,
                db=db,
                organization_id=organization_id,
                user_id=user_id,
                model=evaluation_model,
                test_set=test_set,
                test_configuration=test_configuration,
                project_id=ep_project_id,
                environment=ep_environment,
                score_goal=output.source == "test_result",
                unreported_targets=unreported,
            )

        if output.source == "live":
            logger.debug(f"[MultiTurnRunner] Completed in {execution_time:.2f}ms")

        return execution_time, penelope_trace, metrics_results
