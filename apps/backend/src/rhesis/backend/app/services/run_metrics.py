"""The metrics a run was given, with a target for that run only.

A run (a re-score, usually) can judge a metric on another target than its saved one. The
choice is checked against the metric's class when the run is requested and stored with the
run's metrics. When the run loads its metrics, the target replaces the saved one on the
loaded row, without being written back.
"""

from typing import Any, Dict, Iterable, List, Mapping, Optional

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from rhesis.backend.app.constants import MetricConfigKey, RunMetricKey
from rhesis.backend.app.crud.metric import get_metrics_by_ids
from rhesis.backend.app.schemas.metric import (
    accepted_params,
    check_metric_config,
    named_expectations,
)


class InvalidRunTarget(ValueError):
    """A run's target a metric can't take (422)."""


def _target_config(metric: Any, target: Any) -> Dict[str, Any]:
    """``target`` as the metric would store it, or InvalidRunTarget naming its choices."""
    name = metric.name or metric.class_name
    try:
        checked = check_metric_config(
            metric.class_name,
            # With its settings, which its class checks too.
            {**(metric.config or {}), MetricConfigKey.TARGET.value: target},
            ground_truth_required=bool(metric.ground_truth_required),
            names=named_expectations(metric),
            accepted=accepted_params(metric.evaluation_examples),
            score_type=metric.score_type,
        )
    except ValueError as e:
        raise InvalidRunTarget(f"{name}: {e}") from None
    return checked[MetricConfigKey.TARGET.value]


def run_metric_entries(
    db: Session, organization_id: Any, metrics: Optional[Iterable[Any]]
) -> Optional[List[Dict[str, Any]]]:
    """The run's metrics as stored on its configuration, or None when it names none.

    Each ``ExecutionMetric`` with a target is checked against its metric's class.

    Raises:
        InvalidRunTarget: a metric is missing, or can't take its target.
    """
    metrics = list(metrics or [])
    if not metrics:
        return None
    wanted = [str(m.id) for m in metrics if m.target is not None]
    found = {str(m.id): m for m in get_metrics_by_ids(db, str(organization_id), wanted)}
    entries = []
    for m in metrics:
        entry: Dict[str, Any] = {RunMetricKey.ID.value: str(m.id), RunMetricKey.NAME.value: m.name}
        if m.target is not None:
            metric = found.get(str(m.id))
            if metric is None:
                raise InvalidRunTarget(f"Metric {m.name} ({m.id}) not found")
            entry[RunMetricKey.TARGET.value] = _target_config(metric, m.target)
        entries.append(entry)
    return entries


def checked_run_targets(metrics: Iterable[Any], targets: Mapping[str, Any]) -> Dict[str, Any]:
    """``targets`` checked against their loaded metrics as a run checks them, as stored.

    Raises:
        InvalidRunTarget: a metric can't take its target.
    """
    return {
        str(m.id): _target_config(m, targets[str(m.id)])
        for m in metrics
        if targets.get(str(m.id)) is not None
    }


def run_targets(entries: Optional[Iterable[Mapping[str, Any]]]) -> Dict[str, Any]:
    """Metric id to the target a run chose for it, for the metrics that have one."""
    return {
        str(entry[RunMetricKey.ID.value]): entry[RunMetricKey.TARGET.value]
        for entry in entries or []
        if isinstance(entry, Mapping)
        and entry.get(RunMetricKey.ID.value)
        and entry.get(RunMetricKey.TARGET.value) is not None
    }


def apply_run_targets(metrics: Iterable[Any], targets: Mapping[str, Any]) -> None:
    """Put each run target on its loaded metric row in place of the saved one.

    Set as the loaded value, so the session never writes it back to the metric."""
    if not targets:
        return
    for metric in metrics:
        target = targets.get(str(metric.id))
        if target is None:
            continue
        if isinstance(target, str):
            target = {"on": target}
        config = dict(metric.config) if isinstance(metric.config, dict) else {}
        config[MetricConfigKey.TARGET.value] = target
        set_committed_value(metric, "config", config)
        # The run's own target wins over a saved target the metric follows.
        set_committed_value(metric, "saved_target_id", None)
