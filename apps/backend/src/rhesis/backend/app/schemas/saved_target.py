"""Saved targets: a named metric target in a project that metrics reference by id."""

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import UUID4, BaseModel, ConfigDict, Field, field_validator, model_validator

from rhesis.backend.app.schemas.base import Base, ServerIdentity

#: The longest name a saved target takes.
SAVED_TARGET_NAME_MAX_LENGTH = 200
SAVED_TARGET_DESCRIPTION_MAX_LENGTH = 2000

#: A target's pass rule: kept on each metric, never on a saved target.
PASS_RULE_KEYS = ("aggregate", "min_share")

_PASS_RULE_REFUSED = (
    "A saved target holds what to judge, not how many must pass: leave out aggregate and "
    "min_share, and set them on each metric that uses it."
)


def check_saved_target(value: Any) -> Dict[str, Any]:
    """``value`` as a saved target stores it: a valid ``Target`` without a pass rule, in the
    form a metric's ``config.target`` holds. ValueError naming the problem otherwise."""
    from rhesis.backend.app.schemas.metric import read_target

    if isinstance(value, dict) and any(key in value for key in PASS_RULE_KEYS):
        raise ValueError(_PASS_RULE_REFUSED)
    try:
        target = read_target(value)
    except ImportError as e:  # a core install, which runs no metric
        raise ValueError("Saved targets need the metrics SDK installed") from e
    if target is None:
        raise ValueError("target is required")
    return target.to_config()


def target_words(target: Any) -> Dict[str, Optional[str]]:
    """A stored target in words, long and short, without a pass rule; None when it can't be
    read (a core install, or a target this SDK no longer takes)."""
    try:
        from rhesis.sdk.metrics.targets import Target

        read = Target.coerce(target)
        return {
            "target_summary": read.describe(pass_rule=False),
            "target_summary_short": read.describe(short=True, pass_rule=False),
        }
    except (ImportError, ValueError, TypeError):
        return {"target_summary": None, "target_summary_short": None}


def _clean_name(name: Optional[str]) -> Optional[str]:
    if name is None:
        return None
    name = name.strip()
    if not name:
        raise ValueError("name can't be empty")
    return name


class SavedTargetCreate(BaseModel):
    """Body of POST /saved_targets. The project is the request's."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=SAVED_TARGET_NAME_MAX_LENGTH)
    description: Optional[str] = Field(default=None, max_length=SAVED_TARGET_DESCRIPTION_MAX_LENGTH)
    target: Any

    @field_validator("name")
    @classmethod
    def _name(cls, value: Optional[str]) -> Optional[str]:
        return _clean_name(value)

    @field_validator("target")
    @classmethod
    def _target(cls, value: Any) -> Dict[str, Any]:
        return check_saved_target(value)


class SavedTargetUpdate(BaseModel):
    """Body of PUT /saved_targets/{id}: only what changes. A new target changes what every
    metric using it judges from their next run."""

    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, max_length=SAVED_TARGET_NAME_MAX_LENGTH)
    description: Optional[str] = Field(default=None, max_length=SAVED_TARGET_DESCRIPTION_MAX_LENGTH)
    target: Any = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: Optional[str]) -> Optional[str]:
        return _clean_name(value)

    @field_validator("target")
    @classmethod
    def _target(cls, value: Any) -> Optional[Dict[str, Any]]:
        return None if value is None else check_saved_target(value)


class SavedTargetReference(BaseModel):
    """The saved target a metric follows, on the metric."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID4
    name: str


class SavedTarget(Base, ServerIdentity):
    """A saved target as the API returns it."""

    id: UUID4
    name: str
    description: Optional[str] = None
    target: Dict[str, Any]
    organization_id: Optional[UUID4] = None
    user_id: Optional[UUID4] = None
    updated_by_id: Optional[UUID4] = None
    created_at: Optional[Any] = None
    updated_at: Optional[Any] = None
    target_summary: Optional[str] = None
    """What it picks, in words, as ``Metric.target_summary`` reads but without a pass rule."""
    target_summary_short: Optional[str] = None
    metric_count: int = 0
    """How many live metrics use it."""

    @model_validator(mode="after")
    def _words(self) -> "SavedTarget":
        words = target_words(self.target)
        self.target_summary = words["target_summary"]
        self.target_summary_short = words["target_summary_short"]
        return self


class SavedTargetSaved(SavedTarget):
    """A created or updated saved target, with what the write noticed but didn't refuse."""

    warnings: List[str] = []
    metrics_updated: List[str] = []
    """The metrics whose target the update changed, by name."""


class SavedTargetUsage(BaseModel):
    """A metric that uses a saved target."""

    id: UUID4
    name: str
    class_name: Optional[str] = None
    backend_type: Optional[str] = None
    pass_rule_summary: Optional[str] = None
    """The metric's own pass rule as a sentence ("All tool calls must pass.")."""


class ProposedPart(str, Enum):
    """Which part of a target a proposed condition sets."""

    KIND = "kind"
    NAME = "name"
    WITHIN = "within"
    WHERE = "where"


class ProposedCondition(BaseModel):
    """One condition "Evaluate spans like this" proposes from a span."""

    part: ProposedPart
    label: str
    """The condition in words: "Name is `issue_refund`"."""
    field: Optional[str] = None
    """The field it reads: an attribute key, or a special field such as ``status``."""
    op: Optional[str] = None
    value: Any = None
    checked: bool
    """Proposed on: it names what spans like this one share. Off: it may narrow too much."""
    note: Optional[str] = None
    """Why it is offered or off, such as "every tool call in your traces has it"."""


class SpanTargetProposal(BaseModel):
    """A target proposed from one span's attributes, leaving out values only that call has."""

    span_id: str
    preset: Optional[str] = None
    """The preset for the span's kind (``tool_call``), when there is one."""
    conditions: List[ProposedCondition]
    left_out: List[str]
    """Attribute keys the span carries that are different on every call, never proposed."""
    target: Optional[Dict[str, Any]] = None
    """The target the proposed conditions make; None when they pick nothing."""
    target_summary: Optional[str] = None
