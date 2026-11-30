"""Metrics named for one run or re-score: by id or name, with an optional target."""

import uuid
from typing import Any, Dict, Optional, Union

from rhesis.sdk.clients import APIClient, Endpoints, Methods

#: A metric as a run takes it: its id or name, or a dict with ``id`` or ``name`` and
#: optionally ``target`` (a preset such as ``"retrieval"``, a target dict, or a ``Target``).
MetricRef = Union[str, Dict[str, Any]]


def resolve_metric_id(metric: str, client: Optional[APIClient] = None) -> str:
    """The id of a metric given by id or by name (looked up through ``GET /metrics``)."""
    try:
        uuid.UUID(metric)
        return metric
    except ValueError:
        pass
    client = client or APIClient()
    results = client.send_request(
        endpoint=Endpoints.METRICS,
        method=Methods.GET,
        params={"$filter": f"name eq '{metric}'"},
    )
    items = results if isinstance(results, list) else [results] if results else []
    if not items:
        raise ValueError(f"Metric not found: {metric}")
    return str(items[0]["id"])


def _target_config(target: Any) -> Any:
    to_config = getattr(target, "to_config", None)
    return to_config() if callable(to_config) else target


def run_metric(metric: MetricRef, client: Optional[APIClient] = None) -> Dict[str, Any]:
    """``metric`` as a run's request names it: ``{"id", "name"}``, plus ``target`` for a
    target that applies to this run only."""
    if not isinstance(metric, dict):
        return {"id": resolve_metric_id(str(metric), client), "name": str(metric)}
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
