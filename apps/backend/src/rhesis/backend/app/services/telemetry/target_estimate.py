"""What judging a target's units with a metric would cost, from a preview's traces.

Units are counted as production evaluation judges them: each root span (each turn of a
conversation) on its own, at most ``MAX_JUDGED_SPANS`` under it. The metric is run on a sample
of those units with a model that records each prompt and answers none. Units that send no
prompt (the metric finds nothing to judge) count no call; the rest count the class's
``MODEL_CALLS_PER_UNIT``. A few prompts are counted as the hosted spend cap counts them, and
priced with the model production evaluation would use.
"""

import dataclasses
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.config.settings import get_model_settings
from rhesis.backend.app.constants import NOT_SETTINGS, MetricBackendType
from rhesis.backend.app.crud.metric import get_metric
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.quota.hosted_pricing import listed_cost_usd, schema_text
from rhesis.backend.app.schemas.metric import (
    ESTIMATE_COUNTED_PROMPTS,
    ESTIMATE_SAMPLED_UNITS,
    ESTIMATED_OUTPUT_TOKENS,
    ESTIMATED_OUTPUT_TOKENS_WITH_CITATIONS,
    MetricDraft,
    TargetEstimate,
    accepted_params,
    default_judge_class,
    named_expectations,
    supported_target_values,
)
from rhesis.backend.app.schemas.metric_types import ScoreType, ThresholdOperator
from rhesis.backend.app.services.telemetry.evaluation_context import (
    project_judge_models,
    project_judge_principal,
)
from rhesis.backend.app.utils.database_exceptions import ItemDeletedException
from rhesis.backend.app.utils.usage_tracking import shown_name, shown_platform_model
from rhesis.backend.app.utils.user_model_utils import model_name_for, shown_model_name
from rhesis.backend.metrics.applicability import metric_class, metric_target, missing_expectation
from rhesis.backend.metrics.metric_config import (
    TARGET_KEY,
    metric_model_to_config,
)
from rhesis.sdk.entities.trace import Span, Trace
from rhesis.sdk.metrics import MetricConfig
from rhesis.sdk.metrics.targets import (
    MAX_JUDGED_SPANS,
    PER_UNIT,
    Target,
    TargetKind,
    Unit,
    check_target,
    evaluate_unit,
)
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.models.input_tokens import estimate_input_tokens

logger = logging.getLogger(__name__)

#: Fields of a judge's answer that hold citations, which make the answer longer.
_CITATION_FIELDS = ("relevant_spans", "relevant_turns")
#: Settings in ``parameters`` that name the judge's model; the recording model replaces it.
_MODEL_PARAMETERS = ("model_id", "provider", "model")
#: The name a metric not saved yet is built under.
DRAFT_METRIC_NAME = "Draft metric"
DEFAULT_THRESHOLD_OPERATOR = ThresholdOperator.GREATER_THAN_OR_EQUAL.value
#: The models a class takes when it doesn't say: text models.
_TEXT_MODELS = (BaseLLM,)
#: Rounding of the estimate's averages and prices.
_AVERAGE_DIGITS = 2
_PRICE_DIGITS = 6
_PER_THOUSAND = 1000


@dataclass(frozen=True)
class EstimateSubject:
    """The metric a preview estimates, before its model is known."""

    row: models.Metric
    """A stored metric, or a draft's row that never reaches the database."""
    backend: str
    model_id: Optional[Any]
    target: Any
    """A saved metric's own target, else its class's default; None for a draft."""


@dataclass(frozen=True)
class EstimatedMetric:
    """What the estimate needs to know about a metric."""

    config: Optional[MetricConfig]
    """How to build it; None when its class makes no model calls or can't be estimated."""
    calls_per_unit: Optional[int]
    """``MODEL_CALLS_PER_UNIT`` of its class; None when it can't be estimated."""
    model: Optional[str]
    """The ``provider/model`` it is judged with, which prices it."""
    shown_model: Optional[str] = None
    """What the estimate calls that model."""


@dataclass
class _Rendered:
    """What running the metric on the sampled units showed."""

    prompts: List[List[Dict[str, Any]]] = dataclasses.field(default_factory=list)
    cites: bool = False
    sampled: int = 0
    not_applicable: int = 0
    failed: int = 0


class _Recorded(BaseException):
    """Ends a metric's evaluation once its prompt is recorded. A BaseException, so a judge's
    own error handling (which catches Exception and logs it) lets it through."""


class _RecordingModel(BaseLLM):
    """A model that records each prompt and never calls anything."""

    def __init__(self, model_name: str):
        super().__init__(model_name)
        self.prompts: List[List[Dict[str, Any]]] = []
        self.cites = False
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
        self.cites = self.cites or any(field in fields for field in _CITATION_FIELDS)
        self.prompts.append(messages)
        raise _Recorded

    def generate_batch(self, *args, **kwargs):
        raise _Recorded


# ---------------------------------------------------------------------------
# Which metric, and its model
# ---------------------------------------------------------------------------


def _class_name(metric: Any) -> Optional[str]:
    return metric.class_name or default_judge_class(metric.score_type)


def _metric_class(subject: EstimateSubject) -> Any:
    """The native class the metric is built from; None for framework and code metrics (an
    SDK function records its parameters in ``evaluation_examples``)."""
    if accepted_params(subject.row.evaluation_examples) is not None:
        return None
    return metric_class({"backend": subject.backend, "class_name": _class_name(subject.row)})


def load_subject(
    db: Session,
    user: User,
    organization_id: str,
    metric_id: Optional[Any] = None,
    draft: Optional[MetricDraft] = None,
) -> Optional[EstimateSubject]:
    """The metric a preview estimates. Raises ``LookupError`` for a metric the caller can't
    see."""
    if draft is not None:
        # The model only names the price; the row never loads it.
        fields = draft.model_dump(mode="json", exclude={"backend_type", "config", "model_id"})
        fields["threshold_operator"] = fields["threshold_operator"] or DEFAULT_THRESHOLD_OPERATOR
        config = {k: v for k, v in (draft.config or {}).items() if k not in NOT_SETTINGS}
        row = models.Metric(name=DRAFT_METRIC_NAME, **fields, config=config or None)
        backend = draft.backend_type or MetricBackendType.RHESIS
        return EstimateSubject(row, backend, draft.model_id, None)
    if metric_id is None:
        return None
    try:
        row = get_metric(db, metric_id, organization_id, str(user.id))
    except ItemDeletedException as e:
        raise LookupError("Metric not found") from e
    if row is None:
        raise LookupError("Metric not found")
    backend = row.backend_type.type_value if row.backend_type else MetricBackendType.RHESIS
    target = (row.config or {}).get(TARGET_KEY) or metric_target(row)
    return EstimateSubject(row, backend, row.model_id, target)


def check_subject_target(subject: EstimateSubject, target: Target) -> None:
    """Refuse a target the metric can't take, as evaluation does, with the same message
    (``ValueError``)."""
    row = subject.row
    supported = supported_target_values(
        row.class_name,
        ground_truth_required=bool(row.ground_truth_required),
        names=named_expectations(row),
        evaluation_examples=row.evaluation_examples,
        score_type=row.score_type,
    )
    check_target(None, target, supported=[TargetKind(value) for value in supported or ()])


def _production_model(
    db: Session, user: User, organization_id: str, project_id: str, subject: EstimateSubject
) -> Tuple[str, str]:
    """The model production evaluation judges the metric with: its own, else the project's
    evaluation model (``project_judge_models``), or the text model beside it for a class that
    can't take a decision model. Without a built model, the project owner's by name. Second,
    what the user may see it called."""
    if subject.model_id:
        return _named_for(db, user, str(subject.model_id))
    try:
        default, text = project_judge_models(db, organization_id, project_id)
    except QuotaExceededError:
        default = text = None
    supported = getattr(_metric_class(subject), "SUPPORTED_MODEL_TYPES", _TEXT_MODELS)
    if subject.row.score_type != ScoreType.CATEGORICAL:  # a score needs a text model
        supported = _TEXT_MODELS
    model = default if isinstance(default, supported) else text
    if model is not None:
        return model.model_name, shown_name(model, model.model_name)
    principal = project_judge_principal(db, project_id)
    if principal is None:
        default_name = get_model_settings().evaluation_model
        return default_name, shown_platform_model(default_name)
    return _named_for(db, principal)


def _named_for(db: Session, user: User, override: Optional[str] = None) -> Tuple[str, str]:
    return (
        model_name_for(db, user, "evaluation", override),
        shown_model_name(db, user, "evaluation", override),
    )


def _build_config(row: models.Metric) -> MetricConfig:
    config = metric_model_to_config(row)
    config.class_name = _class_name(row)
    parameters = {
        key: value
        for key, value in (config.parameters or {}).items()
        if key not in _MODEL_PARAMETERS
    }
    return dataclasses.replace(config, parameters=parameters)


def estimated_metric(
    db: Session, user: User, organization_id: str, project_id: str, subject: EstimateSubject
) -> EstimatedMetric:
    """The metric to estimate, with the model it is judged with. ``db`` must be scoped to the
    project, which ``project_judge_models`` reads."""
    cls = _metric_class(subject)
    calls = getattr(cls, "MODEL_CALLS_PER_UNIT", None) if cls else None
    if not calls:
        return EstimatedMetric(config=None, calls_per_unit=calls, model=None)
    model, shown = _production_model(db, user, organization_id, project_id, subject)
    return EstimatedMetric(_build_config(subject.row), calls, model, shown)


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------


def _root_of(trace: Trace) -> Dict[int, int]:
    """Each span (by identity) to the index of the root span it sits under."""
    roots: Dict[int, int] = {}
    for index, root in enumerate(trace.root_spans):
        stack: List[Span] = [root]
        while stack:
            span = stack.pop()
            roots[id(span)] = index
            stack.extend(span.children)
    return roots


def judged_units(trace: Trace, target: Target, units: Sequence[Unit]) -> Tuple[List[Unit], bool]:
    """The units production evaluation judges in ``trace``, and whether the cap left some
    out. A per-unit target is judged under each root span (each turn of a conversation) on
    its own, at most ``MAX_JUDGED_SPANS`` there; the conversation and the run are one unit."""
    if target.on not in PER_UNIT:
        return list(units), False
    roots = _root_of(trace)
    groups: Dict[Optional[int], List[Unit]] = {}
    for unit in units:
        groups.setdefault(roots.get(id(unit.span)), []).append(unit)
    judged = [unit for group in groups.values() for unit in group[:MAX_JUDGED_SPANS]]
    return judged, any(len(group) > MAX_JUDGED_SPANS for group in groups.values())


def _run_on(metric: Any, target: Target, unit: Unit) -> str:
    """Run the metric on one unit: ``"sent"`` when it sent a prompt, ``"skipped"`` when it
    judged without one, ``"failed"`` when it raised first."""
    try:
        evaluate_unit(metric, target, unit, None)
    except _Recorded:
        return "sent"
    except Exception:
        logger.debug("target_estimate.unit_not_rendered", exc_info=True)
        return "failed"
    return "skipped"


def _render(estimated: EstimatedMetric, target: Target, units: Sequence[Unit]) -> _Rendered:
    """Run the metric on ``units`` with a model that records each prompt and calls nothing."""
    from rhesis.backend.metrics.strategies.local import prepare_metrics

    rendered = _Rendered(sampled=len(units))
    if missing_expectation(estimated.config, None):
        # A live trace has nothing to compare with, so evaluation asks no model.
        rendered.not_applicable = len(units)
        return rendered
    recorder = _RecordingModel(estimated.model or "")
    prepared = prepare_metrics([estimated.config], model=recorder)
    if not prepared:
        # The metric can't be built yet (a draft missing a setting): nothing renders.
        rendered.failed = len(units)
        return rendered
    _, metric, _, _ = prepared[0]
    for unit in units:
        outcome = _run_on(metric, target, unit)
        rendered.not_applicable += outcome == "skipped"
        rendered.failed += outcome == "failed"
    rendered.prompts = recorder.prompts
    rendered.cites = recorder.cites
    return rendered


def _input_tokens(model: str, prompts: Sequence[List[Dict[str, Any]]]) -> Optional[int]:
    counted = prompts[:ESTIMATE_COUNTED_PROMPTS]
    if not counted:
        return None
    total = sum(estimate_input_tokens(model, messages) for messages in counted)
    return round(total / len(counted))


def _price(result: TargetEstimate, model: Optional[str], calls_per_trace: float) -> None:
    if calls_per_trace == 0:
        result.cost_usd_per_trace = result.cost_usd_per_1000_traces = 0.0
        return
    if not model or result.input_tokens_per_call is None:
        return
    per_call = listed_cost_usd(
        model, result.input_tokens_per_call, result.output_tokens_per_call or 0
    )
    if per_call is not None:
        result.cost_usd_per_trace = round(per_call * calls_per_trace, _PRICE_DIGITS)
        result.cost_usd_per_1000_traces = round(
            per_call * calls_per_trace * _PER_THOUSAND, _PRICE_DIGITS
        )


def estimate(
    estimated: EstimatedMetric,
    target: Target,
    judged: Sequence[Sequence[Unit]],
    capped_traces: int,
) -> TargetEstimate:
    """The estimate for ``judged``, the units evaluation judges in each trace read."""
    per_trace = sum(len(units) for units in judged) / len(judged) if judged else 0.0
    result = TargetEstimate(
        judged_units_per_trace=round(per_trace, _AVERAGE_DIGITS),
        model_calls_per_unit=estimated.calls_per_unit,
        capped_traces=capped_traces,
    )
    if estimated.calls_per_unit is None:
        return result
    if estimated.calls_per_unit == 0:
        result.model_calls_per_trace = 0.0
        _price(result, estimated.model, 0.0)
        return result
    sample = [unit for units in judged for unit in units][:ESTIMATE_SAMPLED_UNITS]
    rendered = _render(estimated, target, sample)
    sending = rendered.sampled - rendered.not_applicable
    share = sending / rendered.sampled if rendered.sampled else 0.0
    calls_per_trace = per_trace * estimated.calls_per_unit * share
    result.model_calls_per_trace = round(calls_per_trace, _AVERAGE_DIGITS)
    result.sampled_units = rendered.sampled
    result.not_applicable_units = rendered.not_applicable
    result.failed_units = rendered.failed
    result.model = estimated.shown_model or estimated.model
    result.input_tokens_per_call = _input_tokens(estimated.model or "", rendered.prompts)
    result.output_tokens_per_call = (
        ESTIMATED_OUTPUT_TOKENS_WITH_CITATIONS if rendered.cites else ESTIMATED_OUTPUT_TOKENS
    )
    _price(result, estimated.model, calls_per_trace)
    return result
