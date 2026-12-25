"""
Local strategy for metric evaluation.

Handles all metrics that run locally (rhesis, deepeval, etc.) via the SDK
MetricFactory.  Owns the parallel execution pipeline that was previously
part of MetricEvaluator.
"""

import asyncio
import concurrent.futures
import dataclasses
import logging
import time
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy.orm import Session
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    wait_exponential,
)

from rhesis.backend.app.config.settings import get_job_limit_settings
from rhesis.backend.app.constants import MetricEntryKey
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.usage_attribution import with_usage_attribution
from rhesis.backend.app.utils.ssrf_http_client import validate_outbound_url
from rhesis.backend.metrics.applicability import needs_model
from rhesis.backend.metrics.inputs import EvaluationInputs
from rhesis.backend.metrics.metric_config import a_evaluate_metric, evaluate_metric, wants_trace
from rhesis.backend.metrics.result_builder import MetricResultBuilder
from rhesis.backend.metrics.score_evaluator import ScoreEvaluator
from rhesis.backend.metrics.strategies.base import OnMetricComplete
from rhesis.sdk.metrics import BaseMetric, MetricConfig, MetricResult
from rhesis.sdk.metrics.base import UnsupportedModelType
from rhesis.sdk.metrics.targets import ResultKey
from rhesis.sdk.models.request_timeout import scoped_request_timeout

logger = logging.getLogger(__name__)

# Maximum number of retry attempts for transient failures
METRIC_MAX_RETRIES = 3

# Retry backoff configuration (exponential: 1s, 2s, 4s, 8s, 10s)
METRIC_RETRY_MIN_WAIT = 1
METRIC_RETRY_MAX_WAIT = 10

# Detail fields worth surfacing alongside score/reason/is_successful. Without this,
# MetricResultBuilder's fixed field list drops them, so a re-scored run loses the per-criterion
# breakdown that the live run displayed. The criteria keys, `adversarial` and `contract` come
# from GoalAchievementJudge; `relevant_turns` from any judge that scored a conversation, and is
# what marks the turns a metric failed on. Precision, recall and the two tool name lists come
# from ToolCallTrajectory.
#
# Deliberately NOT `**result.details`: `_get_base_details(prompt)` puts the entire rendered
# evaluation prompt in `details["prompt"]`, and that must not be echoed into stored
# test_metrics (size, and it discloses internal prompt text). Metric-agnostic on purpose --
# it simply copies whichever of these keys a result happens to carry, so it costs nothing
# for metrics that don't have them.
_EXTRA_DETAIL_KEYS = (
    "criteria_evaluations",
    "criteria_total",
    "criteria_met",
    "criteria_failed",
    "failed_criteria",
    "all_criteria_met",
    "confidence",
    "turn_count",
    "adversarial",
    "contract",
    "relevant_turns",
    "scoring_backend",
    "precision",
    "recall",
    "expected_tool_calls",
    "actual_tool_calls",
    ResultKey.TARGET,
    ResultKey.MATCHED,
    ResultKey.PASSED,
    ResultKey.SPANS,
    ResultKey.NOT_APPLICABLE,
    ResultKey.INCONCLUSIVE,
    # The plural noun of the units judged, for "3 of 4 retrievals passed".
    ResultKey.LABEL,
    # What a rule read and what it compared it with.
    ResultKey.MEASURED,
    ResultKey.EXPECTED,
    # The spans a judge reading the trace cited.
    ResultKey.RELEVANT_SPANS,
)


def evaluation_deadline(evaluation_timeout: Optional[int] = None) -> float:
    """Create a monotonic deadline using resolved evaluation budget."""

    if evaluation_timeout is None:
        evaluation_timeout = get_job_limit_settings().evaluation_timeout

    return time.monotonic() + evaluation_timeout


def effective_judge_timeout(deadline: float) -> float:
    limits = get_job_limit_settings()

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Evaluation deadline exceeded")

    return min(remaining, limits.judge_call_timeout)


def _extract_extra_details(details: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Curated, size-bounded subset of a result's details worth storing alongside it."""
    extra = {key: details[key] for key in _EXTRA_DETAIL_KEYS if key in details}
    return extra or None


class LocalStrategy:
    """Evaluates metrics locally via the SDK MetricFactory.

    Handles all non-sdk backends (rhesis, deepeval, etc.) by instantiating
    metric objects through MetricFactory and running them in a thread pool.
    Acts as the default/fallback strategy in MetricEvaluator.
    """

    def __init__(
        self,
        model: Optional[Any] = None,
        db: Optional[Session] = None,
        organization_id: Optional[str] = None,
        score_evaluator: Optional[ScoreEvaluator] = None,
        metric_models: Optional[Dict[str, Any]] = None,
        require_model: bool = False,
        text_model: Optional[Any] = None,
        evaluation_timeout: Optional[int] = None,
    ) -> None:
        self._require_model = require_model
        self._model = model
        self._text_model = text_model
        self._db = db
        self._organization_id = organization_id
        self._score_evaluator = score_evaluator or ScoreEvaluator()
        self._metric_models = metric_models
        self._evaluation_timeout = evaluation_timeout

    @property
    def evaluation_timeout(self) -> int:
        """The resolved evaluation budget, falling back to deployment settings."""
        if self._evaluation_timeout is not None:
            return self._evaluation_timeout

        return get_job_limit_settings().evaluation_timeout

    def backend_value(self) -> str:
        return "__local__"

    def evaluate(
        self,
        configs: List[MetricConfig],
        inputs: EvaluationInputs,
        *,
        max_workers: int = 5,
    ) -> Dict[str, Any]:
        """Evaluate all local strategy configs in parallel."""
        deadline = evaluation_deadline(self.evaluation_timeout)

        refused: List[Dict[str, Any]] = []
        metric_tasks = prepare_metrics(
            configs,
            model=self._model,
            db=self._db,
            organization_id=self._organization_id,
            metric_models=self._metric_models,
            refused=refused,
            require_model=self._require_model,
            text_model=self._text_model,
        )
        results = self._execute_metrics_in_parallel(metric_tasks, inputs, max_workers, deadline)
        _merge_refused(results, refused)
        return results

    async def a_evaluate(
        self,
        configs: List[MetricConfig],
        inputs: EvaluationInputs,
        *,
        max_workers: int = 5,
        on_metric_complete: OnMetricComplete = None,
    ) -> Dict[str, Any]:
        """Async evaluate using asyncio.gather over metric.a_evaluate().

        Mirrors the sync path's resilience: bounded concurrency via semaphore,
        per-metric retry for transient failures, and an overall timeout.
        """
        deadline = evaluation_deadline(self.evaluation_timeout)

        refused: List[Dict[str, Any]] = []
        metric_tasks = prepare_metrics(
            configs,
            model=self._model,
            db=self._db,
            organization_id=self._organization_id,
            metric_models=self._metric_models,
            refused=refused,
            require_model=self._require_model,
            text_model=self._text_model,
        )
        if not metric_tasks:
            logger.warning("No metrics to evaluate (async)")
            return _merge_refused({}, refused)

        # Reading the trace is a blocking database read; do it once, off the event loop.
        if any(wants_trace(metric, config.target) for _, metric, config, _ in metric_tasks):
            await asyncio.to_thread(inputs.load_trace)

        metric_keys, results = self._generate_unique_metric_keys(metric_tasks)
        sem = asyncio.Semaphore(max_workers)

        async def _eval_one(
            unique_key: str,
            class_name: str,
            metric: BaseMetric,
            metric_config: MetricConfig,
            backend: str,
        ) -> Tuple[str, Dict[str, Any]]:
            async with sem:
                key, result = await self._a_eval_one_with_retry(
                    unique_key, class_name, metric, metric_config, backend, inputs, deadline
                )
                if on_metric_complete:
                    try:
                        on_metric_complete(key, result)
                    except Exception:
                        pass
                return key, result

        coros = [
            _eval_one(key, cn, m, mc, b)
            for (cn, m, mc, b), key in zip(metric_tasks, metric_keys, strict=True)
        ]

        try:
            eval_results = await asyncio.wait_for(
                asyncio.gather(*coros, return_exceptions=True),
                timeout=max(0.0, deadline - time.monotonic()),
            )
        except asyncio.TimeoutError:
            logger.error(f"Overall async metric timeout ({self.evaluation_timeout}s) reached")
            eval_results = []

        for item in eval_results:
            if isinstance(item, Exception):
                logger.error(f"Unexpected gather exception: {item}")
                continue
            key, val = item
            results[key] = val

        self._handle_incomplete_metrics(results, metric_keys, metric_tasks)
        _stamp_metric_ids(results, metric_keys, metric_tasks)
        _merge_refused(results, refused)
        self._log_evaluation_summary(results)
        return results

    async def _a_eval_one_with_retry(
        self,
        unique_key: str,
        class_name: str,
        metric: BaseMetric,
        metric_config: MetricConfig,
        backend: str,
        inputs: EvaluationInputs,
        deadline: float,
    ) -> Tuple[str, Dict[str, Any]]:
        """Evaluate a single metric with retry for transient errors."""
        last_exc: Optional[Exception] = None
        for attempt in range(1, METRIC_MAX_RETRIES + 2):
            try:
                effective_judge_timeout(deadline)

                with scoped_request_timeout(
                    lambda: effective_judge_timeout(deadline),
                    remaining_budget=lambda: deadline - time.monotonic(),
                ):
                    result = await a_evaluate_metric(
                        metric,
                        inputs,
                        metric_config.target,
                        lambda r: self._is_successful(r, metric_config),
                    )

                description = metric_config.description or f"{class_name} evaluation metric"

                return unique_key, MetricResultBuilder.success(
                    score=result.score,
                    reason=result.details.get("reason", f"Score: {result.score}"),
                    is_successful=self._is_successful(result, metric_config),
                    backend=backend,
                    name=metric_config.name or class_name,
                    class_name=class_name,
                    description=description,
                    threshold=metric_config.threshold,
                    reference_score=metric_config.reference_score,
                    extra=_extract_extra_details(result.details),
                )
            except (TimeoutError, ConnectionError, OSError) as e:
                last_exc = e
                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    break

                if attempt <= METRIC_MAX_RETRIES:
                    wait = min(
                        METRIC_RETRY_MAX_WAIT,
                        METRIC_RETRY_MIN_WAIT * (2 ** (attempt - 1)),
                    )

                    if wait >= remaining:
                        break

                    logger.warning(
                        f"Async metric '{class_name}' transient error "
                        f"(attempt {attempt}/{METRIC_MAX_RETRIES + 1}), "
                        f"retrying in {wait}s: {e}"
                    )

                    await asyncio.sleep(wait)
                    continue

                logger.error(
                    f"Async metric '{class_name}' failed after "
                    f"{METRIC_MAX_RETRIES + 1} attempts: {e}",
                    exc_info=True,
                )
            except Exception as e:
                last_exc = e
                logger.error(f"Async metric '{class_name}' failed: {e}", exc_info=True)
                break

        return unique_key, MetricResultBuilder.error(
            reason=f"Evaluation failed: {str(last_exc)}",
            backend=backend,
            name=metric_config.name or class_name,
            class_name=class_name,
            description=(metric_config.description or f"{class_name} evaluation metric"),
            error=str(last_exc),
            error_type=type(last_exc).__name__,
            threshold=(metric_config.threshold if metric_config.threshold is not None else 0.0),
        )

    # ============================================================================
    # METRIC KEY GENERATION
    # ============================================================================

    def _generate_unique_metric_keys(
        self, metric_tasks: List[Tuple[str, BaseMetric, MetricConfig, str]]
    ) -> Tuple[List[str], Dict[str, Any]]:
        # Keys only keep same-named metrics apart in this dict; each result carries its own
        # name and id, which is what gets stored. A stable order keeps the keys repeatable.
        def _stable_sort_key(index: int) -> Tuple[str, str, str]:
            _, _, metric_config, _ = metric_tasks[index]
            return (
                metric_config.name or "",
                metric_config.class_name or "",
                str(metric_config.id or ""),
            )

        order = sorted(range(len(metric_tasks)), key=_stable_sort_key)

        used_keys: set = set()
        assigned: Dict[int, str] = {}
        for index in order:
            class_name, metric, metric_config, backend = metric_tasks[index]
            metric_name = metric_config.name
            base_key = metric_name if metric_name and metric_name.strip() else class_name

            unique_key = base_key
            counter = 1
            while unique_key in used_keys:
                unique_key = f"{base_key}_{counter}"
                counter += 1

            used_keys.add(unique_key)
            assigned[index] = unique_key

        metric_keys = [assigned[index] for index in range(len(metric_tasks))]
        results: Dict[str, Any] = {key: None for key in metric_keys}

        return metric_keys, results

    # ============================================================================
    # METRIC SUBMISSION
    # ============================================================================

    def _submit_metric_evaluations(
        self,
        executor: concurrent.futures.ThreadPoolExecutor,
        metric_tasks: List[Tuple[str, BaseMetric, MetricConfig, str]],
        metric_keys: List[str],
        inputs: EvaluationInputs,
        deadline: float,
    ) -> Dict[concurrent.futures.Future, Tuple[str, str, MetricConfig, str]]:
        future_to_metric: Dict[concurrent.futures.Future, Tuple[str, str, MetricConfig, str]] = {}

        for (class_name, metric, metric_config, backend), unique_key in zip(
            metric_tasks, metric_keys, strict=True
        ):
            # ThreadPoolExecutor does not carry contextvars into its workers
            # the way asyncio.to_thread does, and an LLM judge running here
            # emits token usage that has to name an org. Without this the
            # judge's tokens land in the unattributed bucket.
            future = executor.submit(
                with_usage_attribution(self._evaluate_metric_with_retry),
                metric,
                metric_config,
                inputs,
                deadline,
            )
            future_to_metric[future] = (unique_key, class_name, metric_config, backend)

        return future_to_metric

    # ============================================================================
    # RESULT COLLECTION
    # ============================================================================

    def _collect_metric_results(
        self,
        future_to_metric: Dict[concurrent.futures.Future, Tuple[str, str, MetricConfig, str]],
        results: Dict[str, Any],
        total_metrics: int,
        timeout: float,
    ) -> Tuple[int, int]:
        completed_count = 0
        failed_count = 0

        try:
            for future in concurrent.futures.as_completed(future_to_metric, timeout=timeout):
                unique_key, class_name, metric_config, backend = future_to_metric[future]

                try:
                    result = self._process_metric_result(future, class_name, metric_config, backend)
                    results[unique_key] = result
                    completed_count += 1
                    logger.debug(
                        f"✓ Metric '{unique_key}' completed successfully "
                        f"({completed_count}/{total_metrics})"
                    )
                except Exception as e:
                    results[unique_key] = MetricResultBuilder.error(
                        reason=f"Evaluation failed: {str(e)}",
                        backend=backend,
                        name=metric_config.name or class_name,
                        class_name=class_name,
                        description=metric_config.description or f"{class_name} evaluation metric",
                        error=str(e),
                        error_type=type(e).__name__,
                        threshold=metric_config.threshold
                        if metric_config.threshold is not None
                        else 0.0,
                    )
                    failed_count += 1
                    completed_count += 1
                    logger.error(
                        f"✗ Metric '{unique_key}' failed ({completed_count}/{total_metrics}): {e}"
                    )

        except concurrent.futures.TimeoutError:
            logger.error(
                f"⏱ Overall timeout ({timeout}s) reached. "
                f"{completed_count}/{total_metrics} metrics completed"
            )
        except Exception as e:
            logger.error(f"Unexpected error in result collection: {e}", exc_info=True)

        return completed_count, failed_count

    # ============================================================================
    # INCOMPLETE METRIC HANDLING
    # ============================================================================

    def _handle_incomplete_metrics(
        self,
        results: Dict[str, Any],
        metric_keys: List[str],
        metric_tasks: List[Tuple[str, BaseMetric, MetricConfig, str]],
    ) -> int:
        incomplete_metrics = [key for key, val in results.items() if val is None]

        if incomplete_metrics:
            logger.error(f"⚠ {len(incomplete_metrics)} metrics incomplete: {incomplete_metrics}")

            # Build O(1) lookup once rather than calling list.index() (O(n)) per key.
            key_to_task = {key: metric_tasks[i] for i, key in enumerate(metric_keys)}

            for key in incomplete_metrics:
                class_name, _, metric_config, backend = key_to_task[key]

                results[key] = MetricResultBuilder.timeout(
                    backend=backend,
                    name=metric_config.name or class_name,
                    class_name=class_name,
                    description=metric_config.description or f"{class_name} evaluation metric",
                    threshold=metric_config.threshold
                    if metric_config.threshold is not None
                    else 0.0,
                    timeout_seconds=self.evaluation_timeout,
                )

        return len(incomplete_metrics)

    # ============================================================================
    # SUMMARY LOGGING
    # ============================================================================

    def _log_evaluation_summary(self, results: Dict[str, Any]) -> None:
        successful = sum(1 for r in results.values() if r and r.get("is_successful", False))
        failed = sum(1 for r in results.values() if r and not r.get("is_successful", False))
        logger.debug(
            f"📊 Metric evaluation complete: {successful} successful, "
            f"{failed} failed/timed out (total: {len(results)})"
        )

    # ============================================================================
    # RETRY WRAPPER
    # ============================================================================

    def _is_successful(self, result: MetricResult, metric_config: MetricConfig) -> Optional[bool]:
        """The metric's own verdict when it gives one, else its score against the threshold.
        None for an inconclusive result, or a target that matched nothing."""
        details = result.details
        if details.get("inconclusive") or details.get("not_applicable"):
            return None
        if details.get("is_successful") is not None:
            return details["is_successful"]
        if result.score is None and "is_successful" in details:
            return None
        return self._score_evaluator.evaluate_score(
            score=result.score,
            threshold=metric_config.threshold,
            threshold_operator=metric_config.threshold_operator,
            reference_score=metric_config.reference_score,
            categories=metric_config.categories,
            passing_categories=metric_config.passing_categories,
        )

    def _evaluate_metric_with_retry(
        self,
        metric: BaseMetric,
        metric_config: MetricConfig,
        inputs: EvaluationInputs,
        deadline: float,
    ) -> MetricResult:

        def should_retry(exc: BaseException) -> bool:
            return (
                isinstance(exc, (TimeoutError, ConnectionError, OSError))
                and time.monotonic() < deadline
            )

        retry_wait = wait_exponential(
            multiplier=1, min=METRIC_RETRY_MIN_WAIT, max=METRIC_RETRY_MAX_WAIT
        )

        def stop_retrying(retry_state) -> bool:
            wait = retry_wait(retry_state)

            return (
                retry_state.attempt_number >= METRIC_MAX_RETRIES + 1
                or time.monotonic() + wait >= deadline
            )

        @retry(
            retry=retry_if_exception(should_retry),
            stop=stop_retrying,
            wait=retry_wait,
            before_sleep=before_sleep_log(logger, logging.WARNING),
            reraise=True,
        )
        def _execute_with_retry():
            effective_judge_timeout(deadline)

            with scoped_request_timeout(
                lambda: effective_judge_timeout(deadline),
                remaining_budget=lambda: deadline - time.monotonic(),
            ):
                return self._evaluate_metric(metric, metric_config, inputs)

        try:
            return _execute_with_retry()
        except Exception as e:
            logger.error(
                f"Metric '{metric.name}' evaluation failed: {e}",
                exc_info=True,
            )
            raise

    # ============================================================================
    # SINGLE METRIC EVALUATION
    # ============================================================================

    def _evaluate_metric(
        self, metric: BaseMetric, metric_config: MetricConfig, inputs: EvaluationInputs
    ) -> MetricResult:
        logger.debug(f"Evaluating metric '{metric.name}'")
        return evaluate_metric(
            metric,
            inputs,
            metric_config.target,
            lambda result: self._is_successful(result, metric_config),
        )

    def _process_metric_result(
        self,
        future: concurrent.futures.Future,
        class_name: str,
        metric_config: MetricConfig,
        backend: str,
    ) -> Dict[str, Any]:
        try:
            result = future.result()
            description = metric_config.description or f"{class_name} evaluation metric"

            logger.debug(f"Completed metric '{class_name}' with score {result.score}")
            return MetricResultBuilder.success(
                score=result.score,
                reason=result.details.get("reason", f"Score: {result.score}"),
                is_successful=self._is_successful(result, metric_config),
                backend=backend,
                name=metric_config.name or class_name,
                class_name=class_name,
                description=description,
                threshold=metric_config.threshold,
                reference_score=metric_config.reference_score,
                extra=_extract_extra_details(result.details),
            )

        except Exception as exc:
            import traceback

            logger.error(f"Metric '{class_name}' generated an exception: {exc}", exc_info=True)
            logger.error(f"Backend: {backend}")
            logger.error(f"Metric config: {metric_config}")
            logger.error(f"Exception type: {type(exc).__name__}")
            logger.error(f"Full traceback:\n{traceback.format_exc()}")

            return MetricResultBuilder.error(
                reason=f"Error: {str(exc)}",
                backend=backend,
                name=metric_config.name or class_name,
                class_name=class_name,
                description=metric_config.description or f"{class_name} evaluation metric",
                error=str(exc),
                error_type=type(exc).__name__,
                threshold=metric_config.threshold,
                reference_score=metric_config.reference_score,
            )

    # ============================================================================
    # MAIN ORCHESTRATION
    # ============================================================================

    def _execute_metrics_in_parallel(
        self,
        metric_tasks: List[Tuple[str, BaseMetric, MetricConfig, str]],
        inputs: EvaluationInputs,
        max_workers: int,
        deadline: float,
    ) -> Dict[str, Any]:
        if not metric_tasks:
            logger.warning("No metrics to evaluate")
            return {}

        metric_keys, results = self._generate_unique_metric_keys(metric_tasks)
        total_metrics = len(metric_tasks)

        logger.info(
            f"Starting parallel evaluation of {total_metrics} metrics: {list(results.keys())}"
        )

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_metric = self._submit_metric_evaluations(
                executor, metric_tasks, metric_keys, inputs, deadline
            )

            self._collect_metric_results(
                future_to_metric,
                results,
                total_metrics,
                max(0.0, deadline - time.monotonic()),
            )

            # Cancel queued metrics that have not started.
            for future in future_to_metric:
                if not future.done():
                    future.cancel()

            self._handle_incomplete_metrics(results, metric_keys, metric_tasks)
            _stamp_metric_ids(results, metric_keys, metric_tasks)

        self._log_evaluation_summary(results)

        return results


# ============================================================================
# MODULE-LEVEL HELPERS (metric preparation pipeline)
# ============================================================================


def _resolve_metric_model(
    model_id: str,
    db: Session,
    organization_id: Optional[str],
    metric_name_for_log: str,
) -> Optional[Any]:
    """Fetch a metric-specific LLM model from the database and instantiate it."""
    try:
        from rhesis.backend.app.crud import model as model_crud
        from rhesis.sdk.models.factory import get_model

        model_record = model_crud.get_model(
            db,
            UUID(model_id) if isinstance(model_id, str) else model_id,
            organization_id,
        )

        if model_record and model_record.provider_type:
            from rhesis.backend.app.utils.model_credentials import (
                has_own_credentials,
                tenant_model_kwargs,
            )
            from rhesis.backend.app.utils.usage_tracking import stamp_usage_provenance
            from rhesis.backend.app.utils.user_model_utils import (
                _enforce_model_token_quota,
                _is_hosted_model,
                _is_rhesis_system_model,
                _try_platform_key_model,
            )

            provider = model_record.provider_type.type_value
            # Same normalization as _fetch_and_configure_model: a whitespace-only
            # key must not reach the provider as a real one.
            api_key = (model_record.key or "").strip() or None

            if not has_own_credentials(provider, api_key, model_record.endpoint):
                # Would fall back to this deployment's environment credentials.
                # Returning None drops to the default judge, which is a better
                # outcome than silently evaluating on our own account.
                logger.warning(
                    f"[METRIC_MODEL] Model {model_id} for metric '{metric_name_for_log}' lacks "
                    f"the credential its provider reads; using the default judge instead of "
                    f"running it on this deployment's credentials"
                )
                return None

            if model_record.endpoint and model_record.endpoint.strip():
                # SSRFError lands in the except below, which falls back to the default judge.
                validate_outbound_url(model_record.endpoint.strip(), allow_unresolved=True)
            hosted = _is_hosted_model(provider, api_key)
            if hosted:
                # Raises QuotaExceededError, re-raised below: falling back to the
                # default judge would keep spending on hosted inference.
                _enforce_model_token_quota(db, organization_id)
            if _is_rhesis_system_model(provider, api_key):
                # Same as the default-model path: a key saved for the org, not only
                # the RHESIS_API_KEY env var, authenticates the hosted Rhesis model.
                platform_llm = _try_platform_key_model(
                    db,
                    organization_id,
                    "rhesis",
                    model_record.model_name or "default",
                    "language",
                    metered=True,
                    timeout=get_job_limit_settings().judge_call_timeout,
                )
                if platform_llm is not None:
                    return platform_llm
            llm = stamp_usage_provenance(
                get_model(
                    timeout=get_job_limit_settings().judge_call_timeout,
                    provider=provider,
                    model_name=model_record.model_name,
                    **tenant_model_kwargs(provider, api_key, model_record.endpoint),
                ),
                metered=hosted,
            )
            logger.info(
                f"[METRIC_MODEL] Using metric-specific model for "
                f"'{metric_name_for_log}': {model_record.name} "
                f"(provider={model_record.provider_type.type_value}, "
                f"model={model_record.model_name})"
            )
            return llm

        logger.warning(
            f"[METRIC_MODEL] Model ID {model_id} not found for metric '{metric_name_for_log}'"
        )
    except QuotaExceededError:
        raise
    except Exception as e:
        logger.warning(
            f"[METRIC_MODEL] Error fetching metric-specific model for '{metric_name_for_log}': {e}"
        )
    return None


def _select_metric_model(
    model_id: str,
    db: Optional[Session],
    organization_id: Optional[str],
    metric_name_for_log: str,
    metric_models: Optional[Dict[str, Any]],
) -> Optional[Any]:
    """Pick the judge model for a metric that configured its own `model_id`.

    Prefers a pre-resolved model over the session, because a run judges after its
    session is closed and can only resolve while it is still open.
    Returning None here means the caller falls back to the default judge, so
    every path that cannot honour the override says so at warning level -- a
    silently ignored override is indistinguishable from having configured none.
    """
    if metric_models is not None and model_id in metric_models:
        pre_resolved = metric_models[model_id]
        if isinstance(pre_resolved, QuotaExceededError):
            raise pre_resolved
        if pre_resolved is None:
            logger.warning(
                f"[METRIC_MODEL] Model {model_id} configured for metric "
                f"'{metric_name_for_log}' could not be resolved; using the default judge"
            )
        return pre_resolved

    if db is not None:
        return _resolve_metric_model(model_id, db, organization_id, metric_name_for_log)

    logger.warning(
        f"[METRIC_MODEL] Metric '{metric_name_for_log}' configures model {model_id} but it was "
        f"neither pre-resolved nor resolvable here (no database session); using the default judge"
    )
    return None


def _stamp_metric_ids(
    results: Dict[str, Any],
    metric_keys: List[str],
    metric_tasks: List[Tuple[str, BaseMetric, MetricConfig, str]],
) -> None:
    """Give each result the id of the metric that ran it: the only thing that tells two
    same-named metrics' results apart once stored."""
    for key, (_, _, config, _) in zip(metric_keys, metric_tasks, strict=True):
        result = results.get(key)
        if isinstance(result, dict) and getattr(config, "id", None):
            result.setdefault(MetricEntryKey.METRIC_ID.value, str(config.id))


def _merge_refused(results: Dict[str, Any], refused: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Add refused-metric results under keys no evaluated metric uses.

    Suffixes follow ``_generate_unique_metric_keys``, so duplicate metric names
    never let a refusal overwrite a real result or another refusal.
    """
    for result in refused:
        base_key = result["name"]
        key, counter = base_key, 1
        while key in results:
            key = f"{base_key}_{counter}"
            counter += 1
        results[key] = result
    return results


#: Shown on a metric the run had no model to judge with.
NO_JUDGE_MODEL_REASON = (
    "This metric was not scored because the run had no evaluation model for it. Run the test again."
)


def _no_model_result(metric_config: MetricConfig, backend: str) -> Dict[str, Any]:
    return MetricResultBuilder.error(
        reason=NO_JUDGE_MODEL_REASON,
        backend=backend,
        name=metric_config.name or metric_config.class_name,
        class_name=metric_config.class_name,
        description=metric_config.description or "",
        error=NO_JUDGE_MODEL_REASON,
        error_type="NoJudgeModel",
        threshold=metric_config.threshold,
    )


def _quota_refused_result(
    metric_config: MetricConfig, backend: str, exceeded: QuotaExceededError
) -> Dict[str, Any]:
    return MetricResultBuilder.error(
        reason=str(exceeded),
        backend=backend,
        name=metric_config.name or metric_config.class_name,
        class_name=metric_config.class_name,
        description=metric_config.description or "",
        error=str(exceeded),
        error_type="QuotaExceeded",
        threshold=metric_config.threshold,
    )


def create_metric(
    backend: str, class_name: str, factory_params: Dict[str, Any], text_model: Optional[Any]
) -> BaseMetric:
    """Create a metric, retrying with *text_model* if it can't judge with the model it got."""
    from rhesis.sdk.metrics import MetricFactory

    try:
        return MetricFactory.create(backend, class_name, **factory_params)
    except UnsupportedModelType:
        if text_model is None:
            raise
        logger.info(
            f"[SDK_DIRECT] {class_name} can't use a decision model; using "
            f"{getattr(text_model, 'model_name', None) or type(text_model).__name__}"
        )
        return MetricFactory.create(backend, class_name, **{**factory_params, "model": text_model})


def prepare_metrics(
    metrics: List[MetricConfig],
    model: Optional[Any] = None,
    db: Optional[Session] = None,
    organization_id: Optional[str] = None,
    metric_models: Optional[Dict[str, Any]] = None,
    refused: Optional[List[Dict[str, Any]]] = None,
    require_model: bool = False,
    text_model: Optional[Any] = None,
    failed: Optional[List[Dict[str, str]]] = None,
) -> List[Tuple[str, BaseMetric, MetricConfig, str]]:
    """Instantiate metric objects via SDK factory, resolving models from DB.

    Args:
        metrics: List of metric configurations (may contain None values).
        model: Optional default LLM model for metrics evaluation.
        db: Optional database session for fetching metric-specific models.
        organization_id: Optional organization ID for secure model lookups.
        metric_models: Models already resolved by `model_id` for callers with no live
            session (a run, a re-score). Key present with a value means resolved; key
            present with `None` means resolution was attempted and failed; key absent
            means not attempted, so fall back to resolving against `db`.
        refused: Filled with an error result per metric whose model it can't judge
            with (a decision model on a non-categorical metric), so the run shows
            the metric as errored instead of silently leaving it out.
        require_model: Refuse a metric that has no model to judge with, instead of
            letting the SDK build its own default (wrong model, no usage stamp).
        text_model: Used instead of the default `model` by a metric that can't judge with
            it. A model set on the metric itself is never swapped: that was a choice.
        failed: Filled with ``{"name", "reason"}`` per metric that could not be built,
            so a caller can say which metric failed and why.

    Returns:
        List of tuples containing (class_name, metric_instance, metric_config, backend).
    """
    logger.debug(f"Preparing {len(metrics)} metrics for evaluation")
    metric_tasks: List[Tuple[str, BaseMetric, MetricConfig, str]] = []

    for metric_config in metrics:
        class_name = metric_config.class_name
        backend = getattr(metric_config.backend, "value", metric_config.backend)
        threshold = metric_config.threshold
        parameters = metric_config.parameters or {}
        model_id = parameters.get("model_id")

        try:
            metric_params: Dict[str, Any] = {"threshold": threshold, **parameters}
            metric_name_for_log = metric_config.name or class_name

            metric_model = None

            if model_id:
                try:
                    metric_model = _select_metric_model(
                        model_id, db, organization_id, metric_name_for_log, metric_models
                    )
                except QuotaExceededError as exceeded:
                    logger.warning(f"[METRIC_MODEL] '{metric_name_for_log}' not scored: {exceeded}")
                    if refused is not None:
                        refused.append(_quota_refused_result(metric_config, backend, exceeded))
                    continue

            if metric_model is None and model is not None:
                metric_model = model
                logger.debug(
                    f"[METRIC_MODEL] Using user's default model for '{metric_name_for_log}'"
                )

            if metric_model is None and require_model and needs_model(metric_config):
                logger.error(f"[METRIC_MODEL] No model to judge '{metric_name_for_log}' with")
                if refused is not None:
                    refused.append(_no_model_result(metric_config, backend))
                continue

            if metric_model is not None:
                metric_params["model"] = metric_model

            metric_name = metric_config.name or class_name
            logger.debug(
                f"[SDK_DIRECT] Creating metric directly via SDK: {metric_name or class_name}"
            )

            config_dict = dataclasses.asdict(metric_config)
            if metric_params:
                if config_dict.get("parameters") is None:
                    config_dict["parameters"] = {}
                config_dict["parameters"].update(metric_params)

            params_dict = config_dict.get("parameters", {})
            factory_params = {**config_dict}
            factory_params.update(params_dict)

            factory_params.pop("class_name", None)
            factory_params.pop("backend", None)
            factory_params.pop("parameters", None)

            try:
                metric = create_metric(
                    backend,
                    class_name,
                    factory_params,
                    text_model if metric_model is model else None,
                )
            except UnsupportedModelType as refusal:
                logger.warning(f"[SDK_DIRECT] {refusal}")
                if refused is not None:
                    refused.append(
                        MetricResultBuilder.error(
                            reason=str(refusal),
                            backend=backend,
                            name=metric_name,
                            class_name=class_name,
                            description=metric_config.description or "",
                            error=str(refusal),
                            error_type=type(refusal).__name__,
                            threshold=threshold,
                        )
                    )
                continue
            except Exception as create_error:
                logger.error(
                    f"[SDK_DIRECT] Failed to create metric "
                    f"'{metric_name or class_name}' "
                    f"(class: {class_name}, backend: {backend}): "
                    f"{create_error}",
                    exc_info=True,
                )
                if failed is not None:
                    failed.append({"name": metric_name or "Unknown", "reason": str(create_error)})
                continue

            metric_tasks.append((class_name, metric, metric_config, backend))

        except Exception as e:
            metric_name = metric_config.name or class_name
            error_msg = (
                f"Error preparing metric '{metric_name or class_name}' "
                f"(class: '{class_name}', backend: '{backend}'): {str(e)}"
            )
            logger.error(error_msg, exc_info=True)
            if failed is not None:
                failed.append({"name": metric_name or "Unknown", "reason": str(e)})

    return metric_tasks
