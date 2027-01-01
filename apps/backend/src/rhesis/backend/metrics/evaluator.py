import asyncio
import logging
from typing import Any, Dict, List, Mapping, Optional, Union

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import MetricEntryKey
from rhesis.backend.app.models.metric import Metric as MetricModel
from rhesis.backend.metrics.applicability import (
    applicable,
    metric_target,
    not_applicable_results,
    without_unreported,
)
from rhesis.backend.metrics.inputs import EvaluationInputs, ResponseTrace
from rhesis.backend.metrics.metric_config import validate_metric_configs
from rhesis.backend.metrics.score_evaluator import ScoreEvaluator
from rhesis.backend.metrics.strategies.base import MetricStrategy, OnMetricComplete
from rhesis.backend.metrics.strategies.connector import (
    ConnectorMetricSender,
    ConnectorStrategy,
)
from rhesis.backend.metrics.strategies.local import LocalStrategy
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import Expectations, MetricConfig
from rhesis.sdk.metrics.targets import TARGETS, TargetKind

logger = logging.getLogger(__name__)


def _is_conversation(trace: Union[Trace, ResponseTrace]) -> bool:
    # One response is never a conversation, and isn't read from storage to find out.
    return isinstance(trace, Trace) and trace.is_conversation


class MetricEvaluator:
    """Evaluator that dispatches metric computation to registered backend strategies.

    Responsibilities (SRP):
      - Validate and normalize raw metric configs.
      - Group configs by their backend identifier.
      - Dispatch each group to the matching strategy.
      - Merge results and return.

    Adding a new strategy requires only a new :class:`MetricStrategy`
    implementation and registering it – ``evaluate()`` is never modified.
    """

    def __init__(
        self,
        model: Optional[Any] = None,
        db: Optional[Session] = None,
        organization_id: Optional[str] = None,
        connector_metric_sender: Optional[ConnectorMetricSender] = None,
        extra_strategies: Optional[List[MetricStrategy]] = None,
        metric_models: Optional[Dict[str, Any]] = None,
        require_model: bool = False,
        text_model: Optional[Any] = None,
        unreported_targets: Optional[Mapping[str, str]] = None,
        evaluation_timeout: Optional[int] = None,
    ) -> None:
        """
        Initialize evaluator with optional backend strategy overrides.

        Args:
            model: Optional default LLM model for local metric evaluation.
            db: Optional database session for fetching metric-specific models.
            organization_id: Optional organization ID for secure model lookups.
            connector_metric_sender: Optional async callable for connector-backend metrics.
                Signature: (metric_run_id, metric_name, inputs) -> result dict.
                When *None*, connector-backend metrics return error results.
            extra_strategies: Optional additional (or replacement) strategies.
                Each strategy is registered by its ``backend_value()``.  Use
                this for testing or to add custom backends without subclassing.
            metric_models: Judge models already resolved by `model_id`, for callers
                that have no live session to resolve them with. Required in the batch
                path, which runs after its session is closed; see `prepare_metrics`.
            require_model: Report a local metric left without a model as an error
                instead of letting the SDK build its own default. Set by test runs.
            text_model: What a metric that can't judge with `model` uses instead, when `model`
                is a decision model; see `user_model_utils.text_model_for`.
            unreported_targets: The target kinds the tested endpoint can't report, each
                with the hint that makes it possible (`endpoint_report.unreported_targets`).
                A metric comparing with one is not applicable instead of failing.
            evaluation_timeout: Resolved evaluation budget in seconds.
                When None, uses the deployment default.
        """
        self._unreported = dict(unreported_targets or {})
        score_evaluator = ScoreEvaluator()

        self._local_strategy: MetricStrategy = LocalStrategy(
            model=model,
            db=db,
            organization_id=organization_id,
            score_evaluator=score_evaluator,
            metric_models=metric_models,
            require_model=require_model,
            text_model=text_model,
            evaluation_timeout=evaluation_timeout,
        )

        self._connector_strategy: MetricStrategy = ConnectorStrategy(
            connector_metric_sender=connector_metric_sender,
            score_evaluator=score_evaluator,
        )

        # Build the named strategy registry (backend_value -> strategy)
        self._strategies: Dict[str, MetricStrategy] = {
            self._local_strategy.backend_value(): self._local_strategy,
            self._connector_strategy.backend_value(): self._connector_strategy,
        }

        if extra_strategies:
            for strategy in extra_strategies:
                self._strategies[strategy.backend_value()] = strategy

    @staticmethod
    def _group_by_backend(
        metric_configs: List[MetricConfig],
    ) -> "Dict[str, List[MetricConfig]]":
        """Group validated MetricConfig objects by their backend identifier."""
        groups: Dict[str, List[MetricConfig]] = {}
        for config in metric_configs:
            raw = getattr(config.backend, "value", config.backend)
            backend_val: str = raw if isinstance(raw, str) else "__local__"
            groups.setdefault(backend_val, []).append(config)
        return groups

    def evaluate(
        self,
        metrics: List[Union[Dict[str, Any], MetricConfig, MetricModel]],
        trace: Union[Trace, ResponseTrace],
        expectations: Optional[Expectations] = None,
        *,
        max_workers: int = 5,
        conversation: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """
        Compute metrics using the configured backends.

        Args:
            metrics: List of Metric models, MetricConfig objects, or config dicts.
            trace: What happened: a Trace in hand (a conversation, a production trace), or
                the ``ResponseTrace`` of one response, read from storage only if a metric
                declares ``trace``.
            expectations: What should have happened, from the test. None in production.
            max_workers: Maximum number of parallel workers for local strategy.
            conversation: Whether the trace is a conversation, which decides the metrics
                that apply; read from the trace when not given.

        Returns:
            Dictionary containing scores and details for each metric.
        """
        if not metrics:
            logger.warning("No metrics provided for evaluation")
            return {}

        # Step 1: validate and normalize raw configs
        metric_configs, invalid_metric_results = validate_metric_configs(metrics)

        if not metric_configs:
            logger.warning("No valid metrics found after parsing")
            if invalid_metric_results:
                logger.warning(
                    f"Returning {len(invalid_metric_results)} invalid metrics as error results"
                )
                return invalid_metric_results
            logger.warning("No metrics found at all, returning empty results")
            return {}

        if conversation is None:
            conversation = _is_conversation(trace)
        metric_configs, not_applicable = _split_applicable(
            metric_configs,
            expectations,
            conversation,
            _still_unreported(self._unreported, trace),
        )
        if not metric_configs:
            return _with_not_applicable(dict(invalid_metric_results), not_applicable)

        # Step 2: group configs by backend
        configs_by_backend = self._group_by_backend(metric_configs)
        inputs = EvaluationInputs(trace=trace, expectations=expectations)

        # Step 3: dispatch each group to the matching strategy
        results: Dict[str, Any] = {}
        for backend_val, backend_configs in configs_by_backend.items():
            strategy = self._strategies.get(backend_val, self._local_strategy)
            backend_results = strategy.evaluate(backend_configs, inputs, max_workers=max_workers)
            results.update(backend_results)

        # Step 4: merge invalid metric results
        results.update(invalid_metric_results)

        return _with_metric_ids(_with_not_applicable(results, not_applicable), metric_configs)

    async def a_evaluate(
        self,
        metrics: List[Union[Dict[str, Any], MetricConfig, MetricModel]],
        trace: Union[Trace, ResponseTrace],
        expectations: Optional[Expectations] = None,
        *,
        on_metric_complete: OnMetricComplete = None,
        conversation: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Async version of evaluate — dispatches backends concurrently."""
        if not metrics:
            logger.warning("No metrics provided for async evaluation")
            return {}

        metric_configs, invalid_metric_results = validate_metric_configs(metrics)

        if not metric_configs:
            logger.warning("No valid metrics found after parsing (async)")
            return invalid_metric_results or {}

        if conversation is None:
            conversation = _is_conversation(trace)
        metric_configs, not_applicable = _split_applicable(
            metric_configs,
            expectations,
            conversation,
            _still_unreported(self._unreported, trace),
        )
        if not metric_configs:
            return _with_not_applicable(dict(invalid_metric_results), not_applicable)

        configs_by_backend = self._group_by_backend(metric_configs)
        inputs = EvaluationInputs(trace=trace, expectations=expectations)

        async def _run_backend(backend_val: str, backend_configs: list) -> Dict[str, Any]:
            strategy = self._strategies.get(backend_val, self._local_strategy)
            return await strategy.a_evaluate(
                backend_configs, inputs, on_metric_complete=on_metric_complete
            )

        backend_results = await asyncio.gather(
            *[_run_backend(bv, bc) for bv, bc in configs_by_backend.items()],
            return_exceptions=True,
        )

        results: Dict[str, Any] = {}
        for bv, br in zip(configs_by_backend.keys(), backend_results, strict=True):
            if isinstance(br, Exception):
                logger.error(f"Backend '{bv}' async evaluation failed: {br}")
                continue
            results.update(br)

        results.update(invalid_metric_results)
        return _with_metric_ids(_with_not_applicable(results, not_applicable), metric_configs)


def _with_metric_ids(results: Dict[str, Any], configs: List[MetricConfig]) -> Dict[str, Any]:
    """Stamp each result with the id and target of the metric that produced it, so the
    stored rows name their metric without a lookup by name. A name two metrics in this
    evaluation share gets none: which one a result came from is not known."""
    ids: Dict[str, Any] = {}
    targets: Dict[str, Optional[str]] = {}
    for config in configs:
        shared = config.name in ids
        ids[config.name] = None if shared else getattr(config, "id", None)
        targets[config.name] = None if shared else metric_target(config)
    for name, metric_id in ids.items():
        result = results.get(name)
        if not isinstance(result, dict):
            continue
        if metric_id:
            result.setdefault(MetricEntryKey.METRIC_ID.value, str(metric_id))
        # A result that doesn't say what it judged judged its metric's target.
        if targets[name]:
            result.setdefault(MetricEntryKey.TARGET.value, targets[name])
    return results


def _still_unreported(
    unreported: Mapping[str, str], trace: Union[Trace, ResponseTrace]
) -> Mapping[str, str]:
    """``unreported`` without what a recorded trace holds after all: the app's own calls send
    spans whatever the endpoint's settings say. They don't limit a call Rhesis made, whose
    trace isn't read for this."""
    if isinstance(trace, ResponseTrace):
        return unreported
    return {
        kind: hint
        for kind, hint in unreported.items()
        if not trace.spans(kind=TARGETS[TargetKind(kind)].span_kind)
    }


def _split_applicable(
    metric_configs: List[MetricConfig],
    expectations: Optional[Expectations],
    conversation: bool,
    unreported: Mapping[str, str],
) -> tuple[List[MetricConfig], Dict[str, Any]]:
    """The metrics to run, and not-applicable results for those a test's missing expectation
    or the endpoint's missing data rules out."""
    kept = applicable(metric_configs, expectations, conversation)
    kept_ids = {id(config) for config in kept}
    skipped = [config for config in metric_configs if id(config) not in kept_ids]
    not_applicable = not_applicable_results(skipped, expectations, conversation)
    kept, unreportable = without_unreported(kept, unreported)
    return kept, {**not_applicable, **unreportable}


def _with_not_applicable(results: Dict[str, Any], not_applicable: Dict[str, Any]) -> Dict[str, Any]:
    # A metric that ran keeps its key; a not-applicable one sharing its name gets a suffix.
    for name, result in not_applicable.items():
        key, counter = name, 1
        while key in results:
            key, counter = f"{name}_{counter}", counter + 1
        results[key] = result
    return results
