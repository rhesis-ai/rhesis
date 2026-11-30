"""What judging a target's units with a metric would cost, from a preview's traces.

Units are counted as evaluation counts them (``MAX_JUDGED_SPANS`` per trace), model calls per
unit come from the metric's class (``MODEL_CALLS_PER_UNIT``), and input tokens from the
metric's real prompt: the metric is run on a few units with a model that records each prompt
and answers none, and the prompts are counted as the hosted spend cap counts them.
"""

import dataclasses
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricBackendType
from rhesis.backend.app.crud.metric import get_metric
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota.hosted_pricing import listed_cost_usd, schema_text
from rhesis.backend.app.schemas.metric import (
    ESTIMATE_RENDERED_UNITS,
    ESTIMATED_OUTPUT_TOKENS,
    ESTIMATED_OUTPUT_TOKENS_WITH_CITATIONS,
    MetricDraft,
    TargetEstimate,
    accepted_params,
    builtin_metric_class,
    default_judge_class,
)
from rhesis.backend.app.schemas.metric_types import ThresholdOperator
from rhesis.backend.app.utils.database_exceptions import ItemDeletedException
from rhesis.backend.app.utils.user_model_utils import model_name_for
from rhesis.backend.metrics.metric_config import TARGET_KEY, metric_model_to_config
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import Expectations, MetricConfig
from rhesis.sdk.metrics.targets import MAX_JUDGED_SPANS, Target, Unit, evaluate_unit
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.models.input_tokens import estimate_input_tokens

logger = logging.getLogger(__name__)

#: Fields of a judge's answer that hold citations, which make the answer longer.
_CITATION_FIELDS = ("relevant_spans", "relevant_turns")
#: Settings in ``parameters`` that name the judge's model; the recording model replaces it.
_MODEL_PARAMETERS = ("model_id", "provider", "model")
#: Backends whose classes are the SDK's own: a judge written in the app is "custom".
_NATIVE_BACKENDS = frozenset({MetricBackendType.RHESIS, MetricBackendType.CUSTOM})
#: The name a metric not saved yet is built under.
DRAFT_METRIC_NAME = "Draft metric"
DEFAULT_THRESHOLD_OPERATOR = ThresholdOperator.GREATER_THAN_OR_EQUAL.value
#: Rounding of the estimate's averages and prices.
_AVERAGE_DIGITS = 2
_PRICE_DIGITS = 6
_PER_THOUSAND = 1000


@dataclass(frozen=True)
class EstimatedMetric:
    """What the estimate needs to know about a metric."""

    config: Optional[MetricConfig]
    """How to build it; None when its class can't be built here."""
    calls_per_unit: Optional[int]
    """``MODEL_CALLS_PER_UNIT`` of its class; None when it can't be estimated."""
    model: Optional[str]
    """The ``provider/model`` it is judged with."""


@dataclass
class _Call:
    """One prompt a metric sent."""

    messages: List[Dict[str, Any]]
    cites: bool


class _Recorded(BaseException):
    """Ends a metric's evaluation once its prompt is recorded. A BaseException, so a judge's
    own error handling (which catches Exception and logs it) lets it through."""


class _RecordingModel(BaseLLM):
    """A model that records each prompt and never calls anything."""

    def __init__(self, model_name: str):
        super().__init__(model_name)
        self.calls: List[_Call] = []
        # After init, which wraps a_generate in retries.
        self.a_generate = self._record  # type: ignore[method-assign]

    def load_model(self, *args, **kwargs):
        return None

    async def _record(self, prompt: Any = None, *args, **kwargs) -> Any:
        system_prompt = kwargs.get("system_prompt")
        schema = kwargs.get("schema")
        messages = [{"role": "system", "content": system_prompt}] if system_prompt else []
        messages.append({"role": "user", "content": str(prompt or kwargs.get("prompt") or "")})
        schema_part = schema_text(schema)
        if schema_part:
            messages.append({"role": "system", "content": schema_part})
        fields = getattr(schema, "model_fields", None) or {}
        self.calls.append(_Call(messages, any(field in fields for field in _CITATION_FIELDS)))
        raise _Recorded

    def generate_batch(self, *args, **kwargs):
        raise _Recorded


# ---------------------------------------------------------------------------
# Which metric, and its model
# ---------------------------------------------------------------------------


def _class_name(metric: Any) -> Optional[str]:
    return metric.class_name or default_judge_class(metric.score_type)


def _calls_per_unit(backend: str, metric: models.Metric) -> Optional[int]:
    """The class's model calls per unit. Only native classes declare it; framework and code
    metrics (an SDK function, which records its parameters) can't be estimated."""
    if backend not in _NATIVE_BACKENDS or accepted_params(metric.evaluation_examples) is not None:
        return None
    metric_class = builtin_metric_class(_class_name(metric))
    return getattr(metric_class, "MODEL_CALLS_PER_UNIT", None) if metric_class else None


def _build_config(metric: models.Metric, class_name: Optional[str]) -> MetricConfig:
    config = metric_model_to_config(metric)
    config.class_name = class_name
    parameters = {
        key: value
        for key, value in (config.parameters or {}).items()
        if key not in _MODEL_PARAMETERS
    }
    return dataclasses.replace(config, parameters=parameters)


def _estimated(metric: models.Metric, backend: str, model: Optional[str]) -> EstimatedMetric:
    calls = _calls_per_unit(backend, metric)
    config = _build_config(metric, _class_name(metric)) if calls else None
    return EstimatedMetric(config=config, calls_per_unit=calls, model=model if calls else None)


def saved_metric(metric: models.Metric, model: Optional[str]) -> EstimatedMetric:
    """A stored metric, judged with ``model``."""
    backend = metric.backend_type.type_value if metric.backend_type else MetricBackendType.RHESIS
    return _estimated(metric, backend, model)


def draft_metric(draft: MetricDraft, model: Optional[str]) -> EstimatedMetric:
    """A metric not saved yet, judged with ``model``. Built as a stored one would be, from a
    row that never reaches the database."""
    # The model only names the price; the row never loads it.
    fields = draft.model_dump(mode="json", exclude={"backend_type", "config", "model_id"})
    fields["threshold_operator"] = fields["threshold_operator"] or DEFAULT_THRESHOLD_OPERATOR
    config = {k: v for k, v in (draft.config or {}).items() if k != TARGET_KEY}
    row = models.Metric(name=DRAFT_METRIC_NAME, **fields, config=config or None)
    return _estimated(row, draft.backend_type or MetricBackendType.RHESIS, model)


def _model_name(db: Session, user: User, model_id: Any) -> str:
    """The metric's own model, else the organization's evaluation model, by name."""
    return model_name_for(db, user, "evaluation", str(model_id) if model_id else None)


def metric_to_estimate(
    db: Session,
    user: User,
    organization_id: str,
    metric_id: Optional[Any] = None,
    draft: Optional[MetricDraft] = None,
) -> Tuple[Optional[EstimatedMetric], Optional[Any]]:
    """The metric a preview estimates, and the stored target of a saved one. Raises
    ``LookupError`` for a metric the caller can't see."""
    if draft is not None:
        return draft_metric(draft, _model_name(db, user, draft.model_id)), None
    if metric_id is None:
        return None, None
    try:
        row = get_metric(db, metric_id, organization_id, str(user.id))
    except ItemDeletedException as e:
        raise LookupError("Metric not found") from e
    if row is None:
        raise LookupError("Metric not found")
    stored_target = (row.config or {}).get(TARGET_KEY)
    return saved_metric(row, _model_name(db, user, row.model_id)), stored_target


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------


def judged_units(count: int) -> int:
    """The units evaluation judges in a trace where the target picks ``count``."""
    return min(count, MAX_JUDGED_SPANS)


def _expectations(metric: Any) -> Optional[Expectations]:
    """An empty reference answer for a metric that needs one, as evaluation gives it on a
    trace without a test."""
    return Expectations(response="") if getattr(metric, "requires_ground_truth", False) else None


def _record_prompts(
    estimated: EstimatedMetric, target: Target, units: Sequence[Tuple[Trace, Unit]]
) -> List[_Call]:
    """The prompts the metric sends for each of ``units``, without calling a model."""
    from rhesis.backend.metrics.strategies.local import prepare_metrics

    recorder = _RecordingModel(estimated.model or "")
    prepared = prepare_metrics([estimated.config], model=recorder)
    if not prepared:
        return []
    _, metric, _, _ = prepared[0]
    for _, unit in units[:ESTIMATE_RENDERED_UNITS]:
        try:
            evaluate_unit(metric, target, unit, _expectations(metric))
        except _Recorded:
            pass
        except Exception:
            # A unit the metric can't take (a missing reference answer) sends no prompt.
            logger.debug("target_estimate.unit_not_rendered", exc_info=True)
    return recorder.calls


def _input_tokens(model: str, calls: Sequence[_Call]) -> Optional[int]:
    if not calls:
        return None
    total = sum(estimate_input_tokens(model, call.messages) for call in calls)
    return round(total / len(calls))


def _cost(model: Optional[str], input_tokens: Optional[int], output_tokens: int) -> Optional[float]:
    if not model or input_tokens is None:
        return None
    return listed_cost_usd(model, input_tokens, output_tokens)


def estimate(
    estimated: EstimatedMetric,
    target: Target,
    unit_counts: Sequence[int],
    units: Sequence[Tuple[Trace, Unit]],
) -> TargetEstimate:
    """The estimate for ``unit_counts`` (the units the target picked in each trace read) and
    a few of those ``units`` to render the metric's prompt for."""
    judged = [judged_units(count) for count in unit_counts]
    per_trace = sum(judged) / len(judged) if judged else 0.0
    result = TargetEstimate(
        judged_units_per_trace=round(per_trace, _AVERAGE_DIGITS),
        model_calls_per_unit=estimated.calls_per_unit,
        capped_traces=sum(1 for count in unit_counts if count > MAX_JUDGED_SPANS),
    )
    if estimated.calls_per_unit is None:
        return result
    calls_per_trace = per_trace * estimated.calls_per_unit
    result.model_calls_per_trace = round(calls_per_trace, _AVERAGE_DIGITS)
    if estimated.calls_per_unit == 0:
        result.cost_usd_per_trace = result.cost_usd_per_1000_traces = 0.0
        return result
    calls = _record_prompts(estimated, target, units)
    result.model = estimated.model
    result.input_tokens_per_call = _input_tokens(estimated.model or "", calls)
    cites = any(call.cites for call in calls)
    result.output_tokens_per_call = (
        ESTIMATED_OUTPUT_TOKENS_WITH_CITATIONS if cites else ESTIMATED_OUTPUT_TOKENS
    )
    per_call = _cost(estimated.model, result.input_tokens_per_call, result.output_tokens_per_call)
    if per_call is not None:
        result.cost_usd_per_trace = round(per_call * calls_per_trace, _PRICE_DIGITS)
        result.cost_usd_per_1000_traces = round(
            per_call * calls_per_trace * _PER_THOUSAND, _PRICE_DIGITS
        )
    return result
