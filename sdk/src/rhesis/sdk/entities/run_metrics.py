"""Metrics named for one run or re-score, with an optional target."""

import uuid
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Union

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_entity import odata_text

if TYPE_CHECKING:
    from rhesis.sdk.metrics.metric import Metric

#: A metric as a run takes it: a ``Metric``, its id or name, or a dict with ``id`` or
#: ``name`` and optionally ``target`` (a preset such as ``"retrieval"``, a target dict, or
#: a ``Target``).
MetricRef = Union["Metric", str, Dict[str, Any]]


def _saved_id(metric: Any) -> Optional[str]:
    """The id of a ``Metric`` object; None for anything else."""
    from rhesis.sdk.metrics.metric import Metric, saved_metric_id

    return saved_metric_id(metric) if isinstance(metric, Metric) else None


def resolve_metric_id(metric: Union["Metric", str], client: Optional[APIClient] = None) -> str:
    """The id of a metric given as an object, by id, or by name (looked up on the platform)."""
    if saved_id := _saved_id(metric):
        return saved_id
    if not isinstance(metric, (str, uuid.UUID)) or not str(metric).strip():
        raise TypeError(f"Give a metric, its name or its id, not {metric!r}")
    metric = str(metric)
    try:
        uuid.UUID(metric)
        return metric
    except ValueError:
        pass
    client = client or APIClient()
    results = client.send_request(
        endpoint=Endpoints.METRICS,
        method=Methods.GET,
        params={"$filter": f"name eq {odata_text(metric)}"},
    )
    items = results if isinstance(results, list) else [results] if results else []
    if not items:
        raise ValueError(f"Metric not found: {metric}. Metrics.all() lists the saved ones.")
    if len(items) > 1:
        ids = ", ".join(str(item["id"]) for item in items)
        raise ValueError(f"More than one metric is named {metric!r}. Use an id instead: {ids}")
    return str(items[0]["id"])


def metric_list(metrics: Any) -> List[MetricRef]:
    """``metrics`` as a list. One name would otherwise be read letter by letter."""
    if isinstance(metrics, Iterable) and not isinstance(metrics, (str, dict)):
        return list(metrics)
    raise TypeError(f"metrics takes a list of metrics, such as [metric], not {metrics!r}")


def metric_id_of(metric: MetricRef, client: Optional[APIClient] = None) -> str:
    """The id of a metric to add or remove; a dict must hold it."""
    if not isinstance(metric, dict):
        return resolve_metric_id(metric, client)
    if not metric.get("id"):
        raise ValueError("Metric dict must contain an 'id' key")
    return str(metric["id"])


def _target_config(target: Any) -> Any:
    to_config = getattr(target, "to_config", None)
    return to_config() if callable(to_config) else target


def run_metric(metric: MetricRef, client: Optional[APIClient] = None) -> Dict[str, Any]:
    """``metric`` as a run's request names it: ``{"id", "name"}``, plus ``target`` for a
    target that applies to this run only."""
    if saved_id := _saved_id(metric):
        return {"id": saved_id, "name": str(metric.name or saved_id)}
    if not isinstance(metric, dict):
        return {"id": resolve_metric_id(metric, client), "name": str(metric)}
    if metric.get("id"):
        metric_id = str(metric["id"])
    elif metric.get("name"):
        metric_id = resolve_metric_id(str(metric["name"]), client)
    else:
        raise ValueError("A metric dict needs an 'id' or a 'name'")
    entry = {"id": metric_id, "name": str(metric.get("name") or metric_id)}
    if metric.get("target") is not None:
        entry["target"] = _target_config(metric["target"])
    return entry
