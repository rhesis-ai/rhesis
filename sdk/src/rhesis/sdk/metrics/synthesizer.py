"""Synthesize metric definitions from natural-language descriptions."""

import logging
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union

from jinja2 import Environment, FileSystemLoader
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from rhesis.sdk.entities.endpoint_report import EndpointReport, TargetAvailability
from rhesis.sdk.metrics.base import ScoreType, ThresholdOperator
from rhesis.sdk.metrics.mentions import Mention, mention_problems, mentions
from rhesis.sdk.metrics.targets import PER_SPAN, TARGETS, TargetKind
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.models.factory import get_model

logger = logging.getLogger(__name__)

_ASSETS_DIR = Path(__file__).parent / "assets"


class GeneratedTarget(BaseModel):
    """The target a generated metric proposes: a preset, narrowed by name for a per-span one."""

    on: TargetKind = Field(description="One of the targets the prompt lists.")
    name: Optional[str] = Field(
        default=None,
        description=(
            "Per-span targets only: judge only spans with this tool, agent or model name, "
            'such as "issue_refund". Leave it out to judge every span of the kind.'
        ),
    )


def _target_choices() -> List[Dict[str, Any]]:
    return [
        {
            "on": kind.value,
            "label": preset.label,
            "description": preset.description,
            "per_span": preset.span_kind is not None,
        }
        for kind, preset in TARGETS.items()
        # A judge of the run and of the conversation read the same, so one name is offered.
        if kind is not TargetKind.RUN
    ]


def _ask_for_every_field(schema: Dict[str, Any]) -> None:
    # Gemini leaves optional fields out (max_score, the target); required, it answers null.
    schema["required"] = list(schema.get("properties", {}))


class GeneratedMetric(BaseModel):
    """Schema the LLM fills in when synthesizing a metric."""

    model_config = ConfigDict(json_schema_extra=_ask_for_every_field)

    name: str = Field(
        description=(
            "Short, unique metric name in Title Case with spaces "
            '(e.g. "Factual Accuracy", "Response Completeness")'
        )
    )
    description: str = Field(
        description=(
            "Two to three sentences on what the metric measures, on what "
            "part of the output, and why it matters for this system. "
            "Written for a human scanning a list of metrics; never a "
            "restatement of the name."
        )
    )
    evaluation_prompt: str = Field(
        description=(
            "Evaluation criteria text only. What the test expects is named in double "
            "braces, such as {{ expected.response }}, only when the metric can't be "
            "judged without it. Roughly 6-15 lines: name something "
            "a reader could point at in the output, then one bullet per "
            "testable clause, then score bands tied to conditions rather "
            "than adverbs. The evaluation engine injects runtime context "
            "automatically. For metrics judging each turn, focus on "
            "response-level criteria (accuracy, relevance, safety). For "
            "metrics judging the whole conversation, focus on conversation-level "
            "criteria (goal achievement, turn progression, coherence across turns)."
        )
    )
    evaluation_steps: str = Field(
        description=(
            "4-7 ordered steps the judge follows to reach a score, one "
            "observable action each, scoring last. Format: 'Step N:' on "
            "its own line, the step text below it, steps joined by a line "
            'containing only "---" (e.g. "Step 1:\\nIdentify each factual '
            "claim.\\n---\\nStep 2:\\nCheck each claim against the "
            'provided context.").'
        )
    )
    reasoning: str = Field(
        description=(
            "Three to five sentences on how the judge should justify its "
            "verdict: which span of the output to quote, which criterion "
            "clause to tie it to, what to do when the evidence is "
            "missing, and how to break a tie between two score bands."
        )
    )
    explanation: str = Field(
        description=(
            "Two to four sentences on what a passing versus failing "
            "result means for the system under test, and what the reader "
            "should do about a fail."
        )
    )
    # The platform's score types; improving a binary metric must keep it binary.
    score_type: ScoreType = Field(description='"numeric" or "categorical" for a new metric')
    min_score: Optional[float] = Field(
        default=None,
        description="Minimum score value (numeric metrics only)",
    )
    max_score: Optional[float] = Field(
        default=None,
        description="Maximum score value (numeric metrics only)",
    )
    threshold: Optional[float] = Field(
        default=None,
        description="Pass/fail threshold (numeric metrics only)",
    )
    threshold_operator: Optional[ThresholdOperator] = Field(
        default=None,
        description="Comparison operator for threshold. Only used for numeric metrics.",
    )
    categories: Optional[List[str]] = Field(
        default=None,
        description=(
            "Valid category labels (categorical metrics only). "
            "Must be non-empty when score_type is categorical."
        ),
    )
    passing_categories: Optional[List[str]] = Field(
        default=None,
        description=("Subset of categories that indicate a pass (categorical metrics only)"),
    )
    target: Optional[GeneratedTarget] = Field(
        default=None,
        description=(
            "What the metric judges: a target from the prompt's list, with an optional "
            "name for a per-span target."
        ),
    )
    steps: List[TargetKind] = Field(
        default_factory=list,
        description=(
            "The steps of the endpoint's work the description is about, whatever the "
            'target: "tool_call" for an action the agent takes (a refund, a booking, a '
            'cancellation) or a tool\'s arguments or result, "retrieval" for the documents '
            'it looked up, "model_call", "agent" or "guardrail" for those steps. Empty when '
            "the description is only about the reply or the conversation."
        ),
    )

    @field_validator("steps", mode="before")
    @classmethod
    def _only_steps(cls, steps: Any) -> List[str]:
        # A hint: unknown values, "turn" or "span" say nothing about the step the criteria need.
        kinds = {kind.value for kind in PER_SPAN if kind is not TargetKind.SPAN}
        return [step for step in steps or [] if isinstance(step, str) and step in kinds]

    @model_validator(mode="after")
    def _score_fields_match_score_type(self) -> "GeneratedMetric":
        """The rules the platform applies when saving a metric, so a generated one saves.

        Mirrors ``MetricCreate`` in the backend: ``check_score_fields`` and
        ``check_categories`` in ``schemas/metric_types.py``, and a name that isn't empty.
        """
        if not self.name.strip():
            raise ValueError("name can't be empty")
        target = getattr(self.target, "on", self.target)
        texts = (self.evaluation_prompt, self.evaluation_steps, self.reasoning)
        if problems := list(mention_problems(texts, target)):
            raise ValueError("; ".join(problems))
        categories = [category.strip().lower() for category in self.categories or []]
        if "" in categories:
            raise ValueError("a category can't be empty")
        if len(set(categories)) < len(categories):
            raise ValueError(f"categories lists one twice: {self.categories}")
        if self.score_type == ScoreType.NUMERIC:
            bounds = ("min_score", "max_score", "threshold")
            missing = [f for f in bounds if getattr(self, f) is None]
            if missing:
                raise ValueError(f"{', '.join(missing)} required for numeric metrics")
            if self.min_score >= self.max_score:
                raise ValueError("min_score must be below max_score")
            if not self.min_score <= self.threshold <= self.max_score:
                raise ValueError("threshold must lie between min_score and max_score")
        elif self.score_type == ScoreType.CATEGORICAL:
            if not self.categories or len(self.categories) < 2:
                raise ValueError("at least 2 categories are required for categorical metrics")
            if not self.passing_categories:
                raise ValueError("at least 1 passing category is required for categorical metrics")
            unknown = [c for c in self.passing_categories if c not in self.categories]
            if unknown:
                raise ValueError(f"passing_categories must be among categories, not {unknown}")
        return self


class ImprovedMetric(GeneratedMetric):
    """What an edit returns. An edit chooses only between a turn and the conversation."""

    target: Optional[Literal["turn", "conversation"]] = Field(
        default=None,
        description=(
            'What the metric judges. "turn" judges one request and its response, and '
            'every turn of a conversation. "conversation" judges a whole conversation '
            "at once; on a one-turn test that is the one turn."
        ),
    )


class GeneratedMetricRejected(Exception):
    """The model's metric broke the platform's rules twice; the message says which."""


def _step_target(target: Any, steps: List[str], report: EndpointReport) -> Any:
    """The target, or the step the description is about when the endpoint can't report it.

    A model that sees a step marked not_possible tends to fall back to the turn or the
    conversation, and the metric then judges something other than what was asked. Judging
    the step instead lets the platform say what to map."""
    on = target.get("on") if isinstance(target, dict) else None
    if on in PER_SPAN:
        return target
    for step in steps:
        entry = report.target(step)
        if entry is not None and entry.availability is TargetAvailability.NOT_POSSIBLE:
            return {"on": TargetKind(step).value}
    return target


def _rejection(error: ValidationError) -> str:
    """The validation errors as short lines, without echoing the rejected values."""
    return "\n".join(
        f"- {'.'.join(str(p) for p in err['loc']) or 'metric'}: {err['msg']}"
        for err in error.errors()
    )


class MetricSynthesizer:
    """Synthesize a metric definition from a natural-language description.

    Uses an LLM with a Jinja prompt template to produce all required
    metric fields (name, evaluation_prompt, score_type, thresholds, etc.).

    Example::

        synth = MetricSynthesizer()
        metric_dict = synth.generate(
            "Measure factual accuracy on a 1-5 numeric scale"
        )
    """

    TEMPLATE_FILE = "generate_metric.jinja"
    IMPROVE_TEMPLATE_FILE = "improve_metric.jinja"

    def __init__(
        self,
        model: Optional[Union[str, BaseLLM]] = None,
    ):
        env = Environment(loader=FileSystemLoader(str(_ASSETS_DIR)))
        self.prompt_template = env.get_template(self.TEMPLATE_FILE)
        self.improve_template = env.get_template(self.IMPROVE_TEMPLATE_FILE)

        if isinstance(model, str) or model is None:
            self.model = get_model(model)
        else:
            self.model = model

    def generate(
        self,
        prompt: str,
        report: Optional[Union[EndpointReport, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Generate a metric definition from a natural-language prompt.

        Args:
            prompt: Natural-language description of the desired metric.
            report: What the endpoint the metric is for reports (``Endpoint.report()``).
                The prompt then lists which targets it can give and the names it has
                seen, so the proposed target is one the endpoint reports.

        Returns:
            Dictionary of metric fields suitable for ``MetricCreate``
            or the ``Metric`` entity constructor.

        Raises:
            RuntimeError: If the LLM returns an error response.
        """
        if isinstance(report, dict):
            report = EndpointReport.model_validate(report)
        rendered = self.prompt_template.render(
            prompt=prompt, targets=_target_choices(), report=report
        )

        logger.info(
            "[MetricSynthesizer] Generating metric from prompt (prompt_length=%d, model=%s)",
            len(rendered),
            getattr(self.model, "model_name", type(self.model).__name__),
        )

        metric = self._generate_metric(rendered)
        steps = metric.pop("steps", None) or []
        named = mentions(
            *(metric[f] for f in ("evaluation_prompt", "evaluation_steps", "reasoning"))
        )
        # A step can't be compared with what a test expects, so such a metric keeps its target.
        compares = any(name.startswith(Mention.EXPECTED) for name in named)
        if report is not None and not compares:
            metric["target"] = _step_target(metric.get("target"), steps, report)
        if metric["score_type"] == ScoreType.NUMERIC and metric["threshold_operator"] is None:
            # The platform's default; sending None would store a metric without one.
            metric["threshold_operator"] = ThresholdOperator.GREATER_THAN_OR_EQUAL.value
        return metric

    def _generate_metric(
        self, rendered: str, schema: type[GeneratedMetric] = GeneratedMetric
    ) -> Dict[str, Any]:
        """Ask for a metric; if it breaks a rule, send it back once with the reason.

        Raises:
            RuntimeError: If the LLM returns an error response.
            GeneratedMetricRejected: If the second answer still breaks a rule.
        """
        try:
            return self._ask(rendered, schema)
        except ValidationError as e:
            logger.warning(
                "[MetricSynthesizer] Generated metric rejected, retrying:\n%s", _rejection(e)
            )
            retry = (
                f"{rendered}\n\n## Your previous answer was rejected\n\n{_rejection(e)}\n\n"
                "Return the whole metric again with these fixed."
            )
        try:
            return self._ask(retry, schema)
        except ValidationError as e:
            raise GeneratedMetricRejected(_rejection(e)) from e

    def _ask(self, prompt: str, schema: type[GeneratedMetric]) -> Dict[str, Any]:
        response = self.model.generate(prompt, schema=schema)
        if isinstance(response, dict) and "error" in response:
            raise RuntimeError(str(response["error"]))
        data = response if isinstance(response, dict) else response.model_dump()
        # Providers differ in whether they validate against the schema; this always does.
        return schema.model_validate(data).model_dump(mode="json")

    def improve(self, existing_metric: Dict[str, Any], prompt: str) -> Dict[str, Any]:
        """Improve an existing metric based on natural-language instructions.

        Args:
            existing_metric: Dictionary of the current metric fields.
            prompt: Natural-language edit instructions
                (e.g. "make the threshold stricter").

        Returns:
            Dictionary of updated metric fields.

        Raises:
            RuntimeError: If the LLM returns an error response.
        """
        rendered = self.improve_template.render(
            existing_metric=existing_metric,
            prompt=prompt,
        )

        logger.info(
            "[MetricSynthesizer] Improving metric '%s' (prompt_length=%d, model=%s)",
            existing_metric.get("name", "?"),
            len(rendered),
            getattr(self.model, "model_name", type(self.model).__name__),
        )

        metric = self._generate_metric(rendered, ImprovedMetric)
        metric.pop("steps", None)
        if metric["threshold_operator"] is None:
            # Left out is not a change: a "<" metric must not turn into ">=" and invert.
            metric["threshold_operator"] = existing_metric.get("threshold_operator")
        return metric
