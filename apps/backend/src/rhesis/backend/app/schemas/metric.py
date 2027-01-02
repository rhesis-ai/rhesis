import json
import re
from typing import Any, ClassVar, Dict, List, Optional, Sequence, Tuple, Union

from pydantic import (
    UUID4,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from rhesis.backend.app.auth.capabilities import Permission, ResourceType
from rhesis.backend.app.constants import (
    CODE_METRIC_CLASS,
    JUDGE_CLASS,
    NOT_SETTINGS,
    RETIRED_METRIC_CLASSES,
    MetricBackendType,
    MetricConfigKey,
    MetricType,
)
from rhesis.backend.app.schemas.base import Base, ServerIdentity
from rhesis.backend.app.schemas.kept_in_file import WithFileAffordances
from rhesis.backend.app.schemas.metric_types import (
    ScoreType,
    ThresholdOperator,
    check_categories,
    check_score_fields,
)
from rhesis.backend.app.schemas.references import RequirementReference
from rhesis.backend.app.schemas.saved_target import SavedTargetReference
from rhesis.backend.app.schemas.tag import Tag
from rhesis.backend.app.schemas.type_lookup import TypeLookup


class MetricBase(Base):
    name: str
    description: Optional[str] = None
    evaluation_prompt: str
    evaluation_steps: Optional[str] = None
    reasoning: Optional[str] = None
    score_type: ScoreType
    min_score: Optional[float] = None
    max_score: Optional[float] = None
    reference_score: Optional[str] = (
        None  # @deprecated: kept for transition, use categories instead
    )
    categories: Optional[List[str]] = None  # List of valid categories for categorical metrics
    passing_categories: Optional[List[str]] = None  # Categories that indicate pass
    threshold: Optional[float] = None
    threshold_operator: Optional[ThresholdOperator] = ThresholdOperator.GREATER_THAN_OR_EQUAL
    explanation: Optional[str] = None
    # ID fields (used internally)
    metric_type_id: Optional[UUID4] = None
    backend_type_id: Optional[UUID4] = None
    model_id: Optional[UUID4] = None
    status_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    # String fields (from SDK, will be converted to IDs)
    metric_type: Optional[str] = None
    backend_type: Optional[str] = None
    class_name: Optional[str] = None
    ground_truth_required: Optional[bool] = False
    context_required: Optional[bool] = False
    evaluation_examples: Optional[str] = None
    # Settings of the metric's class, e.g. a trajectory metric's match mode, and under
    # "target" what the metric judges.
    config: Optional[Dict[str, Any]] = None
    # The saved target the metric follows: its config.target is that target plus the
    # metric's own pass rule. Null on an update detaches it, keeping a copy.
    saved_target_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    user_id: Optional[UUID4] = None

    def _score_fields(self) -> Dict[str, Any]:
        return {
            "min_score": self.min_score,
            "max_score": self.max_score,
            "threshold": self.threshold,
            "categories": self.categories,
            "passing_categories": self.passing_categories,
        }


def accepted_params(evaluation_examples: Optional[str]) -> Optional[List[str]]:
    """The parameters an SDK metric's function declares, which metric sync records under
    ``sdk_connection`` in ``evaluation_examples``; None for any other metric."""
    try:
        data = json.loads(evaluation_examples or "")
    except (json.JSONDecodeError, TypeError):
        return None
    connection = data.get("sdk_connection") if isinstance(data, dict) else None
    accepted = connection.get("accepted_params") if isinstance(connection, dict) else None
    return accepted if isinstance(accepted, list) else None


def builtin_metric_class(class_name: Optional[str]) -> Optional[type]:
    """The SDK class a built-in metric is built from, native or DeepEval."""
    from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory

    factory = RhesisMetricFactory()
    if class_name in factory.list_supported_metrics():
        return factory.metric_class(class_name)
    if not class_name or not class_name.startswith(("DeepEval", "DeepTeam")):
        return None
    try:
        from rhesis.sdk.metrics.providers.deepeval.factory import DeepEvalMetricFactory
    except ImportError:
        return None
    return DeepEvalMetricFactory._metrics.get(class_name)


def metric_type_of(class_name: Optional[str], backend_type: Optional[str]) -> str:
    """How a metric scores (a ``MetricType``), from what it runs. Raises ImportError on a core
    install, which doesn't know the classes."""
    backend = (backend_type or "").lower()
    if backend == MetricBackendType.SDK:
        return MetricType.CODE
    if cls := builtin_metric_class(class_name):
        return cls.METRIC_TYPE.value
    if backend and backend not in (MetricBackendType.RHESIS, MetricBackendType.CUSTOM):
        return MetricType.FRAMEWORK
    return MetricType.CODE if class_name else MetricType.JUDGE


#: A judge's texts, which can name expected values. The SDK's ``MENTIONING_TEXT``.
JUDGE_TEXTS = ("evaluation_prompt", "evaluation_steps", "reasoning", "evaluation_examples")


def _read(metric: Any, field: str) -> Any:
    return metric.get(field) if isinstance(metric, dict) else getattr(metric, field, None)


def _takes_names(metric: Any) -> bool:
    """Whether the metric is a judge whose texts can name expected values. Raises ImportError
    on a core install."""
    class_name = _read(metric, "class_name") or default_judge_class(_read(metric, "score_type"))
    return getattr(builtin_metric_class(class_name), "TAKES_NAMES", False) is True


def named_expectations(metric: Any) -> Tuple[str, ...]:
    """The expected values a judge's texts name (``{{ expected.response }}`` is
    ``"response"``), of a row, config or dict; none for a metric that takes no names."""
    try:
        from rhesis.sdk.metrics.mentions import mentions

        if not _takes_names(metric):
            return ()
    except ImportError:  # a core install, which runs no metric
        return ()
    return tuple(name.field for name in mentions(_read(metric, key) for key in JUDGE_TEXTS))


def unknown_names(metric: Any) -> List[str]:
    """A sentence for each ``{{ expected... }}`` in a judge's texts that names nothing."""
    try:
        from rhesis.sdk.metrics.mentions import mention_problems

        if not _takes_names(metric):
            return []
    except ImportError:  # a core install, which runs no metric
        return []
    return list(mention_problems(_read(metric, key) for key in JUDGE_TEXTS))


def metric_targets(
    class_name: Optional[str],
    *,
    ground_truth_required: bool = False,
    names: Sequence[str] = (),
    accepted: Optional[List[str]] = None,
) -> Tuple[List[Any], Any]:
    """The targets a metric can take, and the one it takes when none is chosen (None when
    one must be chosen). They come from its class, from ``accepted`` (the parameters of an
    SDK metric's function), or else are a judge's. ``names`` are the expected values its texts
    name. Raises ImportError on a core install."""
    from rhesis.sdk.metrics.targets import (
        READS_INPUT_OUTPUT,
        ExpectationName,
        JudgedParam,
        TargetKind,
        default_target,
        supported_targets,
        targets_for,
    )

    compares = [*names, *([ExpectationName.RESPONSE] if ground_truth_required else [])]
    cls = builtin_metric_class(class_name)
    if accepted is not None:
        supported = targets_for(accepted, compares=compares)
        reads_turns = bool(READS_INPUT_OUTPUT & set(accepted))
        default = TargetKind.TURN if reads_turns else TargetKind.RUN
    elif cls is not None:
        supported = supported_targets(cls, compares=compares)
        default = default_target(cls)
    else:
        judge_reads = (JudgedParam.INPUT, JudgedParam.OUTPUT, JudgedParam.TRACE)
        supported = targets_for(judge_reads, compares=compares)
        default = TargetKind.TURN
    return supported, default if default in supported else None


def target_summaries(
    config: Optional[Dict[str, Any]], default: Any
) -> Tuple[Optional[str], Optional[str]]:
    """The metric's target in words, long and short: its stored target, else the default
    it is evaluated with. (None, None) when neither can be read, so an old or broken stored
    config never fails a response. Raises ImportError on a core install."""
    from rhesis.sdk.metrics.targets import Target

    stored = (config or {}).get("target") if isinstance(config, dict) else None
    try:
        target = Target.coerce(stored if stored is not None else default)
        if target is None:
            return None, None
        return target.describe(), target.describe(short=True)
    except (ValueError, TypeError):
        return None, None


def default_judge_class(score_type: Any) -> Optional[str]:
    """The class a metric created without one gets, when its score type is a judge's."""
    value = getattr(score_type, "value", score_type)
    return JUDGE_CLASS if value in (ScoreType.NUMERIC.value, ScoreType.CATEGORICAL.value) else None


def supported_target_values(
    class_name: Optional[str],
    *,
    ground_truth_required: bool = False,
    names: Sequence[str] = (),
    evaluation_examples: Optional[str] = None,
    score_type: Any = None,
) -> Optional[List[str]]:
    """The targets a metric can take, as values; None on a core install. A metric without
    a class is the judge its ``score_type`` makes it."""
    try:
        supported, _ = metric_targets(
            class_name or default_judge_class(score_type),
            ground_truth_required=ground_truth_required,
            names=names,
            accepted=accepted_params(evaluation_examples),
        )
    except ImportError:
        return None
    return [kind.value for kind in supported]


def check_metric_config(
    class_name: Optional[str],
    config: Optional[Dict[str, Any]],
    *,
    ground_truth_required: bool = False,
    names: Sequence[str] = (),
    accepted: Optional[List[str]] = None,
    default_target: bool = False,
    score_type: Any = None,
) -> Optional[Dict[str, Any]]:
    """Refuse settings the metric's class would refuse when the metric runs (ValueError).

    ``config["target"]`` says what the metric judges; the other keys are the class's own
    settings. With ``default_target``, a config without a target gets the metric's default.
    A metric without a class is checked as the judge its ``score_type`` makes it.
    """
    if config is None and not default_target:
        return config
    try:
        from rhesis.sdk.metrics.targets import check_target
    except ImportError:  # a core install, which runs no native metric
        return config

    class_name = class_name or default_judge_class(score_type)
    cls = builtin_metric_class(class_name)
    settings = {k: v for k, v in (config or {}).items() if k not in NOT_SETTINGS}
    if hasattr(cls, "validate_config"):
        settings = cls.validate_config(settings)
    settings.update(_target_note(config))
    if review := (config or {}).get(MetricConfigKey.CODE_REVIEW.value):
        settings[MetricConfigKey.CODE_REVIEW.value] = review
    supported, default = metric_targets(
        class_name, ground_truth_required=ground_truth_required, names=names, accepted=accepted
    )
    if (config or {}).get("target") is None:
        if default_target and default is not None:
            return {**settings, "target": {"on": default.value}}
        return settings if config is not None else None
    target = check_target(cls, read_target(config["target"]), supported)
    return {**settings, "target": target.to_config()}


def _target_note(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The note kept with the target, as text. One sent empty or null stays null, so an
    update clears the stored note; ``check_updated_config`` then drops it."""
    key = MetricConfigKey.TARGET_NOTE.value
    if key not in (config or {}):
        return {}
    note = config[key]
    if note is None or (isinstance(note, str) and not note.strip()):
        return {key: None}
    if not isinstance(note, str) or len(note) > TARGET_DESCRIPTION_MAX_LENGTH:
        raise ValueError(
            f"{MetricConfigKey.TARGET_NOTE.value} is text of at most "
            f"{TARGET_DESCRIPTION_MAX_LENGTH} characters"
        )
    return {MetricConfigKey.TARGET_NOTE.value: note.strip()}


def _target_problem(error: Dict[str, Any]) -> str:
    """One validation problem: where it is, then what. A check of the whole target says only
    what, without pydantic's "Value error, " framing."""
    where = " -> ".join(str(loc) for loc in error["loc"])
    what = str(error["ctx"]["error"]) if "error" in error.get("ctx", {}) else error["msg"]
    return f"{where}: {what}" if where else what


def read_target(value: Any) -> Any:
    """``value`` as the SDK's ``Target``, or a ValueError ("Invalid target: …") naming each
    problem, whatever reading it raised, so a route answers 422 and never 500. Raises
    ImportError on a core install."""
    from rhesis.sdk.metrics.targets import Target, UnsupportedTarget

    try:
        return Target.coerce(value)
    except ValidationError as e:
        raise ValueError(f"Invalid target: {'; '.join(map(_target_problem, e.errors()))}") from None
    except UnsupportedTarget as e:
        raise ValueError(f"Invalid target: {e.reason}") from None
    # A shape the SDK didn't expect ("where": 5), or a number too large for it.
    except (ValueError, TypeError, OverflowError, RecursionError) as e:
        raise ValueError(f"Invalid target: {e}") from None


#: Stored settings an update keeps when its config leaves them out: the target and a
#: judge's reading. Other class settings are replaced with the config, as before.
KEPT_ON_UPDATE = tuple(key.value for key in MetricConfigKey)


def updated_config(
    sent: Optional[Dict[str, Any]], stored: Optional[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """The config an update stores: what it sent, with the stored target and judge settings
    for those it left out. A client that sends only a judge's reading (an SDK push without a
    target) keeps the metric's target."""
    if sent is None:
        return None
    kept = {key: (stored or {})[key] for key in KEPT_ON_UPDATE if key in (stored or {})}
    return {**kept, **sent}


def check_updated_config(update: "MetricUpdate", stored: Any) -> Optional[Dict[str, Any]]:
    """``check_metric_config`` for an update, reading what it doesn't send from the stored
    metric. A config sent without a target keeps the stored one, else gets the default."""

    def current(field: str) -> Any:
        value = getattr(update, field)
        sent = field in update.model_fields_set and value is not None
        return value if sent else getattr(stored, field, None)

    stored_config = getattr(stored, "config", None)
    checked = check_metric_config(
        current("class_name"),
        updated_config(update.config, stored_config if isinstance(stored_config, dict) else None),
        ground_truth_required=bool(current("ground_truth_required")),
        names=named_expectations(_with_changes(update, stored)),
        accepted=accepted_params(current("evaluation_examples")),
        default_target=update.config is not None,
        score_type=current("score_type"),
    )
    _drop_cleared_note(checked)
    _drop_stale_note(checked, update.config, stored_config)
    return checked


def _with_changes(update: "MetricUpdate", stored: Any) -> Dict[str, Any]:
    """The fields that decide a metric's names, as the update leaves them."""
    return {
        field: getattr(update if field in update.model_fields_set else stored, field, None)
        for field in ("class_name", "score_type", *JUDGE_TEXTS)
    }


def check_updated_names(update: "MetricUpdate", stored: Any) -> None:
    """Refuse a text naming what no test expects, or what the stored target can't be held to
    (ValueError). What was already wrong with the metric doesn't stop other changes."""
    after = _with_changes(update, stored)
    new = [problem for problem in unknown_names(after) if problem not in unknown_names(stored)]
    if new:
        raise ValueError(new[0])
    names = named_expectations(after)
    config = getattr(stored, "config", None)
    if (
        update.config is not None  # checked with the names it is saved with
        or set(names) <= set(named_expectations(stored))
        or not isinstance(config, dict)
    ):
        return
    check_metric_config(after["class_name"], config, names=names, score_type=after["score_type"])


def _drop_cleared_note(config: Optional[Dict[str, Any]]) -> None:
    if config and config.get(MetricConfigKey.TARGET_NOTE.value, "") is None:
        del config[MetricConfigKey.TARGET_NOTE.value]


def _drop_stale_note(
    checked: Optional[Dict[str, Any]], sent: Optional[Dict[str, Any]], stored: Any
) -> None:
    """A new target sent without a note drops the stored note: it describes the old one."""
    note, target = MetricConfigKey.TARGET_NOTE.value, MetricConfigKey.TARGET.value
    if not checked or note not in checked or not sent or note in sent or target not in sent:
        return
    if not isinstance(stored, dict) or checked.get(target) != stored.get(target):
        del checked[note]


_SCORE_FIELDS = ("min_score", "max_score", "threshold", "categories", "passing_categories")


def check_updated_score_fields(update: "MetricUpdate", stored: Any) -> None:
    """``check_score_fields`` for an update, reading what it doesn't send from the stored
    metric, so a threshold sent alone is still checked against the stored range."""
    sent = update.model_fields_set
    if not sent & {"score_type", *_SCORE_FIELDS}:
        return

    def current(field: str) -> Any:
        value = getattr(update, field)
        return value if field in sent and value is not None else getattr(stored, field, None)

    # Only a changed list: one saved before this rule doesn't stop other changes.
    if update.categories != getattr(stored, "categories", None):
        check_categories(update.categories)
    score_type = current("score_type")
    check_score_fields(
        ScoreType(getattr(score_type, "value", score_type)) if score_type else None,
        partial=True,
        **{field: current(field) for field in _SCORE_FIELDS},
    )


class _ChecksConfig:
    """Checked on writes only: a stored row is read back whatever it holds."""

    #: Whether a metric sent without a target is stored with its default one.
    fills_default_target: ClassVar[bool] = False

    @model_validator(mode="before")
    @classmethod
    def refuse_metric_scope(cls, data: Any) -> Any:
        # Ignoring it would quietly turn a Multi-Turn metric into one judging each turn.
        if isinstance(data, dict) and "metric_scope" in data:
            raise ValueError(
                'metric_scope was replaced by the target: send config {"target": {"on": '
                '"turn"}} for a metric judging each turn, or "conversation" for one judging '
                "the whole conversation. Upgrade rhesis-sdk if it sent this."
            )
        return data

    @model_validator(mode="before")
    @classmethod
    def refuse_retired_classes(cls, data: Any) -> Any:
        # Any other unknown class is taken for code of the customer's, so this would never run.
        name = data.get("class_name") if isinstance(data, dict) else None
        if isinstance(name, str) and name in RETIRED_METRIC_CLASSES:
            raise ValueError(
                f'{name} was replaced by class_name "{JUDGE_CLASS}", whose score_type says '
                "whether it gives a score or a category. Upgrade rhesis-sdk if it sent this."
            )
        return data

    @model_validator(mode="before")
    @classmethod
    def drop_code_review(cls, data: Any) -> Any:
        # A client sending back the config it read sends the review too. Only the server's counts.
        config = data.get("config") if isinstance(data, dict) else None
        key = MetricConfigKey.CODE_REVIEW.value
        if not isinstance(config, dict) or key not in config:
            return data
        return {**data, "config": {k: v for k, v in config.items() if k != key}}

    @model_validator(mode="after")
    def validate_config(self):
        try:
            self.config = check_metric_config(
                self.class_name,
                self.config,
                ground_truth_required=bool(self.ground_truth_required),
                names=named_expectations(self),
                accepted=accepted_params(self.evaluation_examples),
                default_target=self.fills_default_target,
                score_type=self.score_type,
            )
        except (TypeError, OverflowError) as e:
            # Pydantic turns only a ValueError into a 422; anything else would be a 500.
            raise ValueError(str(e)) from None
        if self.fills_default_target:
            # A null note clears a stored one on update; a new metric has none to clear.
            _drop_cleared_note(self.config)
        return self


class _NamesSavedTarget(BaseModel):
    """Writes may name the saved target instead of giving its id."""

    saved_target_name: Optional[str] = Field(default=None, min_length=1)
    """The name of a saved target in the metric's project, in place of ``saved_target_id``."""


_STEP_NUMBER = re.compile(r"^\s*\d+[.)]\s*")


class _StepsAsList(BaseModel):
    """Writes may give evaluation_steps as a list, as coding agents tend to; it is stored as
    numbered lines. Naming the list here puts that form in the OpenAPI and MCP schemas."""

    evaluation_steps: Optional[Union[str, List[str]]] = None

    @field_validator("evaluation_steps", mode="after")
    @classmethod
    def number_the_steps(cls, value: Optional[Union[str, List[str]]]) -> Optional[str]:
        if not isinstance(value, list):
            return value
        steps = [_STEP_NUMBER.sub("", step).strip() for step in value if step.strip()]
        return "\n".join(f"{n}. {step}" for n, step in enumerate(steps, start=1))


class _Named(BaseModel):
    """Writes can't leave a metric without a name."""

    @field_validator("name", mode="after", check_fields=False)
    @classmethod
    def refuse_an_empty_name(cls, name: Optional[str]) -> Optional[str]:
        if name is not None and not name.strip():
            raise ValueError("name can't be empty")
        return name


class MetricCreate(_ChecksConfig, _NamesSavedTarget, _StepsAsList, _Named, MetricBase):
    # Stored, so every reader (the response, the UI, MCP) sees what the metric judges.
    fills_default_target: ClassVar[bool] = True

    @model_validator(mode="after")
    def validate_score_type_fields(self) -> "MetricCreate":
        check_score_fields(self.score_type, **self._score_fields())
        check_categories(self.categories)
        if problems := unknown_names(self):
            raise ValueError(problems[0])
        return self

    @model_validator(mode="after")
    def run_code_on_the_platform(self) -> "MetricCreate":
        if self.class_name == CODE_METRIC_CLASS:
            self.backend_type = self.backend_type or MetricBackendType.RHESIS
        return self


class MetricUpdate(_ChecksConfig, _NamesSavedTarget, _StepsAsList, _Named, MetricBase):
    """The route checks ``config`` again against the stored metric, for the fields the update
    doesn't send (``check_updated_config``)."""

    name: Optional[str] = None
    evaluation_prompt: Optional[str] = None
    score_type: Optional[ScoreType] = None
    threshold_operator: Optional[ThresholdOperator] = None

    @model_validator(mode="after")
    def validate_score_type_fields(self) -> "MetricUpdate":
        check_score_fields(self.score_type, partial=True, **self._score_fields())
        return self


class Metric(MetricBase, ServerIdentity):
    id: UUID4
    tags: Optional[List[Tag]] = []
    # Override string fields with relationship objects for response
    backend_type: Optional[TypeLookup] = None
    metric_type: Optional[TypeLookup] = None
    # The targets the metric can take, for an editor to offer; None on a core install.
    supported_targets: Optional[List[str]] = None
    # What the metric judges, in words ("each tool call named `issue_refund`"); a card puts
    # "on " in front. None on a core install or when the stored target can't be read.
    target_summary: Optional[str] = None
    target_summary_short: Optional[str] = None
    # The saved target the metric follows, by id and name.
    saved_target: Optional[SavedTargetReference] = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _read_targets(self):
        try:
            supported, default = metric_targets(
                self.class_name,
                ground_truth_required=bool(self.ground_truth_required),
                names=named_expectations(self),
                accepted=accepted_params(self.evaluation_examples),
            )
        except ImportError:
            return self
        self.supported_targets = [kind.value for kind in supported]
        self.target_summary, self.target_summary_short = target_summaries(self.config, default)
        return self


class MetricSaved(Metric):
    """A created or updated metric, with what the write noticed but didn't refuse."""

    # Such as a target condition on an attribute key no recent span carries, or a target
    # the endpoint named by ``endpoint_id`` hasn't reported recently.
    warnings: List[str] = []


class TargetChoice(BaseModel):
    """One target from the SDK's registry, as an editor offers it."""

    on: str
    label: str
    description: str
    per_span: bool
    span_kind: Optional[str] = None
    """The span type a per-span target judges one by one (``tool.invoke``, ``retrieval``…)."""
    noun: Optional[str] = None
    """One unit in words ("tool call"); None for a target judged once."""
    noun_plural: Optional[str] = None
    """Several units in words ("tool calls")."""


class ConditionOperatorChoice(BaseModel):
    """An operator a target's condition takes, and what it compares with."""

    op: str
    takes_value: bool
    value_type: str
    """One of the SDK's ``ValueType``: none, number, list, text or pattern."""


class SpecialFieldChoice(BaseModel):
    """A field a condition reads besides span attributes."""

    field: str
    label: str


class ReaderChoice(BaseModel):
    """What ``read`` may name besides an attribute key or an event: the SDK's ``Reader``."""

    reader: str
    label: str


class TargetChoices(BaseModel):
    """What an editor offers for a target: the targets, the parts of a condition, and what
    ``read`` may name."""

    targets: List[TargetChoice] = []
    operators: List[ConditionOperatorChoice] = []
    special_fields: List[SpecialFieldChoice] = []
    readers: List[ReaderChoice] = []
    event_prefix: Optional[str] = None
    """``read`` names an event's value with this prefix: ``event:ai.retrieval.query``."""


#: The traces a target preview reads when none is asked for, and at most.
PREVIEW_TRACES_DEFAULT = 50
PREVIEW_TRACES_LIMIT = 200


class MetricDraft(BaseModel):
    """A metric not saved yet, as an editor holds it: enough to estimate what judging with
    it costs. Fields mean what they mean on ``MetricCreate``."""

    class_name: Optional[str] = None
    """Empty for a judge, which its score type then picks."""
    backend_type: Optional[str] = None
    """The ``BackendType`` value, such as ``rhesis`` (the default) or ``deepeval``."""
    model_id: Optional[UUID4] = None
    score_type: Optional[ScoreType] = None
    min_score: Optional[float] = None
    max_score: Optional[float] = None
    threshold: Optional[float] = None
    threshold_operator: Optional[ThresholdOperator] = None
    categories: Optional[List[str]] = None
    passing_categories: Optional[List[str]] = None
    evaluation_prompt: Optional[str] = None
    evaluation_steps: Optional[str] = None
    reasoning: Optional[str] = None
    evaluation_examples: Optional[str] = None
    ground_truth_required: Optional[bool] = False
    context_required: Optional[bool] = False
    config: Optional[Dict[str, Any]] = None
    """The class's settings, such as ``judge_input``; a ``target`` here is ignored."""


class TargetPreviewRequest(BaseModel):
    """Body of POST /metrics/targets/preview: a target, tried on a project's latest traces,
    and with a metric, what judging those traces with it would cost."""

    project_id: UUID4
    target: Optional[Union[Dict[str, Any], str]] = None
    """A target as a metric's ``config.target`` holds it, or a preset's name. Left out with
    ``metric_id``, the metric's own target."""
    traces: int = Field(default=PREVIEW_TRACES_DEFAULT, ge=1)
    """How many of the latest traces to read; more than ``PREVIEW_TRACES_LIMIT`` reads that many."""
    metric_id: Optional[UUID4] = None
    """A saved metric to estimate the cost of."""
    metric: Optional[MetricDraft] = None
    """A metric not saved yet to estimate the cost of."""
    endpoint_id: Optional[UUID4] = None
    """Read only this endpoint's latest traces: those whose root span names it, and its test
    runs'. In a project with several endpoints, the project's latest traces may hold none of
    the one a metric is for."""

    @field_validator("traces")
    @classmethod
    def _capped(cls, traces: int) -> int:
        return min(traces, PREVIEW_TRACES_LIMIT)

    @model_validator(mode="after")
    def _one_metric(self) -> "TargetPreviewRequest":
        if self.metric_id is not None and self.metric is not None:
            raise ValueError("Send metric_id or metric, not both")
        if self.target is None and self.metric_id is None:
            raise ValueError("target is required unless metric_id names a saved metric")
        return self


#: Output tokens counted per model call, and per call that also cites spans or turns.
ESTIMATED_OUTPUT_TOKENS = 300
ESTIMATED_OUTPUT_TOKENS_WITH_CITATIONS = 400
#: Judged units the estimate runs the metric on, to see which send a prompt.
ESTIMATE_SAMPLED_UNITS = 50
#: Prompts whose tokens the estimate counts.
ESTIMATE_COUNTED_PROMPTS = 5


class TargetEstimate(BaseModel):
    """What judging the previewed traces with a metric would take, worked out from them. An
    estimate, since real prompts vary with each unit's text."""

    judged_units_per_trace: float
    """Units evaluation judges per trace read: at most ``MAX_JUDGED_SPANS`` under each root
    span (each turn of a conversation), and 0 for a trace the target picks nothing in."""
    model_calls_per_unit: Optional[int] = None
    """None when the metric's class can't be estimated (a framework or code metric)."""
    model_calls_per_trace: Optional[float] = None
    """Judged units per trace times the calls per unit, counting only the share of sampled
    units that send a prompt."""
    input_tokens_per_call: Optional[int] = None
    """The metric's real prompt, rendered for a few units and counted. None when no unit
    sent one."""
    output_tokens_per_call: Optional[int] = None
    model: Optional[str] = None
    """What to call the model the metric is judged with in production: ``provider/model``, or
    "Rhesis" for a hosted platform's own."""
    cost_usd_per_trace: Optional[float] = None
    """0 with no model call to make. None when the model has no listed price, when no
    prompt could be rendered, or when the class can't be estimated."""
    cost_usd_per_1000_traces: Optional[float] = None
    capped_traces: int = 0
    """Traces where a root span holds more units than are judged, so only its first count."""
    sampled_units: int = 0
    """Judged units the metric was run on to see which send a prompt."""
    not_applicable_units: int = 0
    """Sampled units the metric judged without a prompt, such as a turn with no steps for
    the Trajectory Judge. They count no call."""
    failed_units: int = 0
    """Sampled units whose prompt couldn't be rendered. They count as calls, priced like
    the others, or leave the cost null when no unit rendered."""


class TargetPreviewSample(BaseModel):
    """One unit the target picked, with its input and output cut short."""

    trace_id: str
    span_id: Optional[str] = None
    name: Optional[str] = None
    input: Optional[str] = None
    output: Optional[str] = None
    duration_ms: Optional[float] = None
    status: Optional[str] = None
    """The SDK's ``SpanStatus``: ok or error."""
    kind: Optional[str] = None
    """The span's kind (``tool.invoke``, ``endpoint.invoke``...), so an editor can label it."""
    reported: bool = False
    """Built from what a response reported: ``duration_ms`` is no measurement."""


class TargetPreview(BaseModel):
    """What a target picks in a project's latest traces, matched as evaluation matches it."""

    traces: int
    """The traces read, at most the number asked for."""
    partial: bool = False
    """Matching ran out of time before every trace was read; the counts are of ``traces``."""
    matching_traces: int
    units: int
    """The units picked in all of them: what the metric would run on."""
    not_applicable_traces: int
    """Traces where the target picks nothing, which a metric scores as not applicable."""
    samples: List[TargetPreviewSample] = []
    target_summary: Optional[str] = None
    """The previewed target in words, as a saved metric's ``target_summary`` reads but
    without the pass rule, which ``pass_rule_summary`` says."""
    target_summary_short: Optional[str] = None
    pass_rule_summary: Optional[str] = None
    """The pass rule as a sentence ("At least 90% of tool calls must pass."); None for a
    target judged once."""
    suggested_name: Optional[str] = None
    """A name for the target if it is saved for other metrics to use."""
    estimate: Optional[TargetEstimate] = None
    """With a metric, what judging these traces with it would take; None without one."""


class TargetWords(BaseModel):
    """A target in words. Worked out from the target itself, so no traces are read."""

    target_summary: str
    """What a metric with this target judges, as ``TargetPreview.target_summary`` reads."""
    target_summary_short: str
    pass_rule_summary: Optional[str] = None
    """The pass rule as a sentence; None for a target judged once."""
    suggested_name: Optional[str] = None
    """A name for the target if it is saved for other metrics to use."""


#: Targets one call to POST /metrics/targets/words may ask about.
TARGET_WORDS_LIMIT = 24


class TargetWordsRequest(BaseModel):
    """Body of POST /metrics/targets/words: the targets to put in words."""

    targets: List[Any] = Field(..., min_length=1, max_length=TARGET_WORDS_LIMIT)
    """Each one a target as ``config.target`` stores it, or a preset's name. An editor sends
    the target it shows and the ones its other choices would make, and keeps the answers."""


#: The longest description a target is read from; the SDK's ``DESCRIPTION_MAX_LENGTH``.
TARGET_DESCRIPTION_MAX_LENGTH = 1000


class TargetDescribeRequest(BaseModel):
    """Body of POST /metrics/targets/describe: what to judge, in words, read against a
    project's latest traces."""

    project_id: UUID4
    description: str = Field(..., min_length=1, max_length=TARGET_DESCRIPTION_MAX_LENGTH)
    endpoint_id: Optional[UUID4] = None
    """Read only this endpoint's latest traces, as the preview does."""
    traces: int = Field(default=PREVIEW_TRACES_DEFAULT, ge=1)

    @field_validator("traces")
    @classmethod
    def _capped(cls, traces: int) -> int:
        return min(traces, PREVIEW_TRACES_LIMIT)

    @field_validator("description")
    @classmethod
    def _not_blank(cls, description: str) -> str:
        if not description.strip():
            raise ValueError("Describe what the metric should judge")
        return description.strip()


class TargetPhraseReading(BaseModel):
    """How one phrase of the description was read, and in how many of the traces read."""

    phrase: str
    reading: str
    """The phrase as a target words it: "each tool call named `issue_refund`"."""
    matching_traces: Optional[int] = None
    notes: List[str] = []
    """What was left out of the phrase, such as a value no span carries."""


class TargetUnmappedPhrase(BaseModel):
    phrase: str
    reason: str


class TargetDescription(BaseModel):
    """A target read from a description. Every condition names a key and values the traces
    read carry; what can't be expressed so is in ``not_mapped``, never guessed."""

    target: Optional[Dict[str, Any]] = None
    """As a metric's ``config.target`` holds it; None when nothing asked for can be judged
    in the traces read, and ``problem`` says why."""
    target_summary: Optional[str] = None
    readings: List[TargetPhraseReading] = []
    not_mapped: List[TargetUnmappedPhrase] = []
    traces: int = 0
    """The traces read."""
    problem: Optional[str] = None
    preview: Optional[TargetPreview] = None


class ModelReference(Base, ServerIdentity):
    id: UUID4
    name: Optional[str] = None
    description: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class MetricDetail(Metric, WithFileAffordances):
    __resource_type__: ClassVar[Optional[str]] = ResourceType.METRIC
    __file_actions__: ClassVar[tuple[str, ...]] = (
        Permission.Metric.UPDATE,
        Permission.Metric.DELETE,
    )

    name: Optional[str] = None
    model: Optional[ModelReference] = None
    requirements: Optional[List[RequirementReference]] = []
    # Filled by the list endpoint only; None elsewhere rather than a misleading 0.
    tuning_cases_count: Optional[int] = None
    # Filled by GET /metrics/{id} only: the attribute keys the target reads that no recent
    # span carries, as the save that stored it warned.
    target_warnings: Optional[List[str]] = None


class GenerateMetricRequest(Base):
    """Request body for POST /metrics/generate.

    The LLM uses the prompt to produce all required metric fields.
    """

    prompt: str
    # The endpoint the metric is for: the proposed target is then one it reports.
    endpoint_id: Optional[UUID4] = None


class ImproveMetricRequest(Base):
    """Request body for POST /metrics/{metric_id}/improve.

    The LLM uses the prompt to update the existing metric fields.
    """

    prompt: str
