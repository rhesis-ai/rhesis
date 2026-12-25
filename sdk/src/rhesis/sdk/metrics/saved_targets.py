"""Saved targets as metrics use them.

A saved target is a named target in a project (``rhesis.sdk.entities.SavedTarget``). It holds
what to judge, never how many units must pass: each metric that follows it keeps its own pass
rule (``aggregate`` and ``min_share``). On the platform a metric's ``config.target`` is the
saved definition plus that pass rule, and editing the saved target changes it on every metric.

A metric's ``target=`` takes a ``SavedTarget``, a ``SavedTargetReference`` (to add a pass rule),
or a saved target's name. A string that is a preset's name (``"tool_call"``) is that preset;
any other string is a saved target's name, looked up in the project when the metric is pushed.
"""

from enum import StrEnum
from typing import Any, Dict, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from rhesis.sdk.metrics.targets import _RENAMED_KINDS, Aggregation, Target, TargetKind


class PassRule(StrEnum):
    """The fields of a target that say how many units must pass. Each metric keeps its own."""

    AGGREGATE = "aggregate"
    MIN_SHARE = "min_share"


#: What the API answers to a saved target sent with a pass rule.
PASS_RULE_REFUSED = (
    "A saved target holds what to judge, not how many must pass: leave out aggregate and "
    "min_share, and set them on each metric that uses it."
)

# Old kind names ("turn") are presets too, not saved target names.
_PRESET_NAMES = frozenset(kind.value for kind in TargetKind) | frozenset(_RENAMED_KINDS)


def saved_definition(value: Any) -> Target:
    """``value`` as a saved target stores it: a ``Target`` without a pass rule. ValueError
    otherwise, with the API's message for a pass rule."""
    if isinstance(value, dict) and any(key in value for key in PassRule):
        raise ValueError(PASS_RULE_REFUSED)
    if value is None:
        raise ValueError("target is required")
    target = Target.coerce(value)
    if target.aggregate is not Aggregation.ALL or target.min_share is not None:
        raise ValueError(PASS_RULE_REFUSED)
    return target


class SavedTargetReference(BaseModel):
    """A saved target a metric follows, by id or name, with the metric's own pass rule.

    ``definition`` is the saved target's conditions when they are known: from a pulled metric
    or a ``SavedTarget``. A reference by name alone gets them from the platform on push.
    """

    model_config = ConfigDict(frozen=True)

    id: Optional[str] = None
    name: Optional[str] = None
    definition: Optional[Target] = None
    aggregate: Aggregation = Aggregation.ALL
    min_share: Optional[float] = Field(default=None, gt=0, le=1)

    @field_validator("definition", mode="before")
    @classmethod
    def _definition(cls, value: Any) -> Optional[Target]:
        # Through coerce, so a target from a newer Rhesis says to upgrade.
        return Target.coerce(value)

    @model_validator(mode="after")
    def _check(self) -> "SavedTargetReference":
        if not self.id and not self.name:
            raise ValueError("A saved target is named by its id or its name")
        if self.definition is not None:
            saved_definition(self.definition)
            self.target()
        elif (self.aggregate is Aggregation.SHARE) != (self.min_share is not None):
            raise ValueError("min_share goes with aggregate 'share', and only with it")
        return self

    @property
    def pass_rule(self) -> Dict[str, Any]:
        """The metric's pass rule as ``config.target`` holds it; empty for "all must pass"."""
        rule: Dict[str, Any] = {}
        if self.aggregate is not Aggregation.ALL:
            rule[PassRule.AGGREGATE.value] = self.aggregate.value
        if self.min_share is not None:
            rule[PassRule.MIN_SHARE.value] = self.min_share
        return rule

    def target(self) -> Optional[Target]:
        """The target the metric judges: the definition with the pass rule. None while the
        definition isn't known."""
        if self.definition is None:
            return None
        return Target.model_validate({**self.definition.to_config(), **self.pass_rule})

    @classmethod
    def from_metric(
        cls, saved_target: Dict[str, Any], target: Optional[Dict[str, Any]]
    ) -> "SavedTargetReference":
        """The reference a stored metric carries (``{"id", "name"}``), with its
        ``config.target`` split into the saved definition and the metric's pass rule."""
        target = dict(target or {})
        rule = {key.value: target.pop(key.value) for key in PassRule if key.value in target}
        return cls(
            id=str(saved_target["id"]) if saved_target.get("id") else None,
            name=saved_target.get("name"),
            definition=target or None,
            **rule,
        )


def take_pushed_saved_target(metric: Any, response: Any) -> None:
    """After a push, the saved target the API resolved (by name, with its definition) and the
    target it makes, on ``metric`` and its config, so it can evaluate locally right away."""
    if not isinstance(response, dict) or not response.get("saved_target"):
        return
    target = (response.get("config") or {}).get("target")
    reference = SavedTargetReference.from_metric(response["saved_target"], target)
    read = reference.target()
    config_target = read.to_config() if read is not None else None
    metric.config.saved_target, metric.config.target = reference, config_target
    if hasattr(metric, "saved_target"):
        metric.saved_target = reference
    if hasattr(metric, "target"):
        metric.target = config_target


def split_metric_target(
    value: Any,
) -> Tuple[Optional[Dict[str, Any]], Optional[SavedTargetReference]]:
    """A metric's ``target=`` as the target it judges (in config form, None while unknown) and
    the saved target it follows (None for a target of its own)."""
    from rhesis.sdk.entities.saved_target import SavedTarget

    if value is None:
        return None, None
    if isinstance(value, SavedTarget):
        value = value.reference()
    elif isinstance(value, str) and value not in _PRESET_NAMES:
        value = SavedTargetReference(name=value)
    if isinstance(value, SavedTargetReference):
        target = value.target()
        return (target.to_config() if target is not None else None), value
    return Target.coerce(value).to_config(), None
