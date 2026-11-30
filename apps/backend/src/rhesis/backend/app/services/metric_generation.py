"""Turning what the metric synthesizer generated into a metric to create."""

from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from rhesis.backend.app.schemas.endpoint_report import EndpointReport
from rhesis.backend.app.schemas.metric import MetricCreate
from rhesis.backend.app.services.endpoint_report import (
    TargetNotPossible,
    check_target_on_endpoint,
)

_FALLBACK = "The metric judges its default target instead."


def _target_config(proposed: Any) -> Optional[Dict[str, Any]]:
    """The proposed target as config: ``{"on": ..., "name": ...}``, without empty fields."""
    if isinstance(proposed, str) and proposed:
        return {"on": proposed}
    if isinstance(proposed, dict):
        return {
            key: getattr(value, "value", value)
            for key, value in proposed.items()
            if value not in (None, "")
        }
    return None


def _checked_on_endpoint(
    target: Dict[str, Any], endpoint: Any, report: EndpointReport
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """The target, or None when the endpoint rules it out, and what to tell the caller."""
    try:
        return target, check_target_on_endpoint(None, endpoint, target, lambda: report)
    except TargetNotPossible as e:
        return None, [f"The proposed target wasn't used. {e} {_FALLBACK}"]
    except ValueError:  # a target the SDK can't read; MetricCreate says so below
        return target, []


def build_generated_metric(
    generated: Dict[str, Any],
    endpoint: Any = None,
    report: Optional[EndpointReport] = None,
) -> Tuple[MetricCreate, List[str]]:
    """The metric to create from the synthesizer's fields, and warnings. A proposed target
    the endpoint rules out, or one the metric can't take, is dropped for the default."""
    generated = dict(generated)
    target = _target_config(generated.pop("target", None))
    warnings: List[str] = []
    if target and endpoint is not None and report is not None:
        target, warnings = _checked_on_endpoint(target, endpoint, report)
    if target:
        try:
            return MetricCreate(**generated, config={"target": target}), warnings
        except ValidationError:
            warnings.append(
                f"The proposed target ({target.get('on')}) doesn't fit this metric. {_FALLBACK}"
            )
    return MetricCreate(**generated), warnings
