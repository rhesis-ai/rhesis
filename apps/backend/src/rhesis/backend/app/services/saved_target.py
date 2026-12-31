"""Saved targets and the metrics that follow them.

A metric that uses a saved target references it by ``saved_target_id``. Its ``config.target``
is the saved target's definition plus the metric's own pass rule, and every edit to the saved
target rewrites it on each metric in the same transaction. So everything that reads a metric's
target (evaluation, the filters, previews, MCP, older SDKs) sees the current one, and a run
judges with the target as it is when the run loads its metrics.
"""

from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Union

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricConfigKey
from rhesis.backend.app.crud.saved_target import (
    find_saved_target_by_name,
    get_saved_target,
    live_saved_target,
    metrics_using,
    set_metric_config,
)
from rhesis.backend.app.schemas.metric import (
    JUDGE_TEXTS,
    MetricCreate,
    MetricUpdate,
    accepted_params,
    check_metric_config,
    named_expectations,
    read_target,
)
from rhesis.backend.app.schemas.saved_target import PASS_RULE_KEYS

_TARGET = MetricConfigKey.TARGET.value


class SavedTargetNotFound(LookupError):
    """No live saved target with that id or name in the project (404, or 422 on a metric)."""


class SavedTargetInUse(Exception):
    """A saved target metrics still use can't be deleted (409)."""

    def __init__(self, name: str, metrics: List[str]):
        self.metrics = metrics
        listed = ", ".join(metrics)
        super().__init__(
            f"{len(metrics)} metric{'s' if len(metrics) != 1 else ''} use “{name}”: {listed}. "
            "Detach it in each of them, or give them another target, then delete it."
        )


class SavedTargetRefused(ValueError):
    """A metric that uses the saved target can't take the new definition (422)."""


def pass_rule_of(target: Any) -> Dict[str, Any]:
    """The metric's own part of a target: its aggregate and min_share."""
    if not isinstance(target, dict):
        return {}
    return {key: target[key] for key in PASS_RULE_KEYS if key in target}


def definition_of(target: Any) -> Optional[Dict[str, Any]]:
    """A target without its pass rule, in the stored form; None when it can't be read."""
    if target is None:
        return None
    try:
        read = read_target(target)
    except (ValueError, ImportError):
        return None
    config = read.to_config()
    return {key: value for key, value in config.items() if key not in PASS_RULE_KEYS}


def resolve_saved_target(
    db: Session,
    organization_id: str,
    saved_target_id: Any = None,
    name: Optional[str] = None,
    lock: bool = False,
) -> models.SavedTarget:
    """The saved target a request names by id or by name, in the request's project. With
    ``lock``, its row is locked for the rest of the request."""
    found = None
    if saved_target_id is not None:
        found = get_saved_target(db, saved_target_id, organization_id, lock=lock)
    elif name:
        found = find_saved_target_by_name(db, name.strip(), lock=lock)
    if found is None:
        named = f"“{name}”" if name else str(saved_target_id)
        raise SavedTargetNotFound(f"No saved target {named} in this project")
    return found


def _combined(definition: Dict[str, Any], metric_target: Any) -> Dict[str, Any]:
    """A saved definition with the metric's pass rule, when its kind takes one."""
    combined = {**definition, **pass_rule_of(metric_target)}
    try:
        read_target(combined)
    except ValueError:
        # A pass rule the new kind can't take ('turn' to 'conversation') falls away.
        return dict(definition)
    return combined


def _checked(metric: Any, config: Dict[str, Any]) -> Dict[str, Any]:
    return check_metric_config(
        getattr(metric, "class_name", None),
        config,
        ground_truth_required=bool(getattr(metric, "ground_truth_required", False)),
        names=named_expectations(metric),
        accepted=accepted_params(getattr(metric, "evaluation_examples", None)),
        score_type=getattr(metric, "score_type", None),
    )


def linked_config(
    metric: Any, definition: Dict[str, Any], config: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    """The config a metric stores when it follows a saved target with this ``definition``: its
    own settings, the definition and its own pass rule, checked against its class
    (ValueError)."""
    config = dict(config or {})
    config[_TARGET] = _combined(definition, config.get(_TARGET))
    # A note describes a target the metric wrote itself; the saved one has its description.
    config.pop(MetricConfigKey.TARGET_NOTE.value, None)
    return _checked(metric, config)


def check_same_project(metric_project_id: Any, saved_target: models.SavedTarget) -> None:
    """A metric follows only a saved target of its own project; a metric every project
    shares (no project) follows none, so one project's edit never reaches the others."""
    if metric_project_id is None or str(metric_project_id) != str(saved_target.project_id):
        raise ValueError(
            f"The saved target “{saved_target.name}” belongs to another project than this "
            "metric. A metric can follow only a saved target of its own project."
        )


# What a target is checked against on a metric (linked_config reads them).
_CLASS_FIELDS = (
    "class_name",
    "ground_truth_required",
    *JUDGE_TEXTS,
    "score_type",
)


def _class_of(metric: Union[MetricCreate, MetricUpdate], stored: Optional[models.Metric]) -> Any:
    """The fields a target is checked against: the update's, else the stored metric's."""
    if stored is None:
        return metric
    sent = metric.model_dump(exclude_unset=True)
    return SimpleNamespace(
        **{
            field: sent[field] if field in sent else getattr(stored, field, None)
            for field in _CLASS_FIELDS
        }
    )


def follow_saved_target(
    db: Session,
    organization_id: str,
    metric: Union[MetricCreate, MetricUpdate],
    project_id: Any,
    stored: Optional[models.Metric] = None,
) -> None:
    """Point ``metric`` at the saved target it names by id or name, its config.target the
    saved definition plus its own pass rule. Raises SavedTargetNotFound for one the project
    doesn't hold, and ValueError for one the metric's class can't take."""
    if metric.saved_target_id is None and not metric.saved_target_name:
        return
    # Locked, so an edit to it can't pass this metric by.
    saved = resolve_saved_target(
        db, organization_id, metric.saved_target_id, metric.saved_target_name, lock=True
    )
    config = metric.config if metric.config is not None else (stored.config if stored else None)
    try:
        check_same_project(project_id, saved)
        metric.config = linked_config(_class_of(metric, stored), saved.target, config)
    except (ValueError, TypeError) as e:
        raise ValueError(f"The saved target “{saved.name}” doesn't fit: {e}") from e
    metric.saved_target_id = saved.id
    metric.saved_target_name = None


def resolved_target(metric: models.Metric) -> Any:
    """What a metric judges when a run loads it: the saved target it follows, read now, with
    the metric's own pass rule; else its own target. A saved target deleted since leaves the
    metric its copy."""
    own = (metric.config or {}).get(_TARGET)
    if metric.saved_target_id is None:
        return own
    # A metric outside a session (or not mapped at all) keeps its copy.
    state = sa_inspect(metric, raiseerr=False)
    db = state.session if state is not None else None
    if db is None:
        return own
    # By id: sessions that load metrics for a run refuse lazy relationship loads.
    saved = live_saved_target(db, metric.saved_target_id)
    return own if saved is None else _combined(saved.target, own)


def refuse_diverging_target(
    metric: models.Metric, sent_config: Optional[Dict[str, Any]], detaching: bool
) -> None:
    """A metric that follows a saved target takes a new pass rule, never new conditions:
    those are edited on the saved target, or the metric is detached first (ValueError)."""
    if detaching or metric.saved_target_id is None or not sent_config:
        return
    sent = sent_config.get(_TARGET)
    if sent is None:
        return
    stored = (metric.config or {}).get(_TARGET)
    if definition_of(sent) != definition_of(stored):
        name = metric.saved_target.name if metric.saved_target else str(metric.saved_target_id)
        raise ValueError(
            f"This metric follows the saved target “{name}”, so its conditions are edited "
            "there. Edit the saved target, or detach it (saved_target_id: null) to change "
            "only this metric."
        )


def apply_to_metrics(
    db: Session, saved_target: models.SavedTarget, definition: Dict[str, Any]
) -> List[str]:
    """Rewrite the target of every metric that follows ``saved_target`` for its new
    ``definition``, keeping each one's pass rule, and return their names. Nothing is written
    when one of them can't take it: SavedTargetRefused names each."""
    rewritten: List[tuple] = []
    refused: List[str] = []
    for metric in metrics_using(db, saved_target.id):
        try:
            rewritten.append((metric, linked_config(metric, definition, metric.config)))
        except (ValueError, TypeError) as e:
            refused.append(f"{metric.name}: {e}")
    if refused:
        raise SavedTargetRefused(
            "Not every metric using this target can judge the new one, so nothing was "
            f"changed. {' '.join(refused)}"
        )
    for metric, config in rewritten:
        set_metric_config(metric, config)
    return [metric.name for metric, _ in rewritten]


def usage_rows(db: Session, saved_target: models.SavedTarget) -> List[Dict[str, Any]]:
    """The metrics that follow a saved target, with each one's pass rule in words."""
    rows = []
    for metric in metrics_using(db, saved_target.id):
        rule = None
        try:
            read = read_target((metric.config or {}).get(_TARGET))
            rule = read.describe_pass_rule() if read is not None else None
        except (ValueError, ImportError):
            pass
        rows.append(
            {
                "id": metric.id,
                "name": metric.name,
                "class_name": metric.class_name,
                "backend_type": metric.backend_type.type_value if metric.backend_type else None,
                "pass_rule_summary": rule,
            }
        )
    return rows
