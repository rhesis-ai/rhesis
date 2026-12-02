"""Turning what the metric synthesizer generated into a metric to create."""

from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from rhesis.backend.app.schemas.endpoint_report import EndpointReport
from rhesis.backend.app.schemas.metric import MetricCreate
from rhesis.backend.app.services.endpoint_report import (
    TargetNotPossible,
    check_criteria_steps,
    check_target_on_endpoint,
    steps_named,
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
) -> List[str]:
    """What to tell the caller about the target on the endpoint."""
    try:
        return check_target_on_endpoint(endpoint, target, lambda: report)
    except TargetNotPossible:
        raise
    except ValueError:  # a target the SDK can't read; MetricCreate says so below
        return []


def build_generated_metric(
    generated: Dict[str, Any],
    endpoint: Any = None,
    report: Optional[EndpointReport] = None,
) -> Tuple[MetricCreate, List[str]]:
    """The metric to create from the synthesizer's fields, and warnings. A proposed target
    the metric can't take is dropped for the default. Raises ``TargetNotPossible``, whose
    message says what to map, when the endpoint rules the target out, or rules out a step
    the criteria read under a coarser target: a metric judging something else instead
    would look like it covers the request."""
    generated = dict(generated)
    target = _target_config(generated.pop("target", None))
    warnings: List[str] = []
    checking = endpoint is not None and report is not None
    if target and checking:
        warnings = _checked_on_endpoint(target, endpoint, report)
    metric: Optional[MetricCreate] = None
    if target:
        try:
            metric = MetricCreate(**generated, config={"target": target})
        except ValidationError:
            warnings.append(
                f"The proposed target ({target.get('on')}) doesn't fit this metric. {_FALLBACK}"
            )
    else:
        warnings.append(f"The generator proposed no target. {_FALLBACK}")
    if metric is None:
        metric, target = MetricCreate(**generated), None
    if checking:
        # On the target saved: a fallback to the turn is the stand-in this refuses.
        criteria = steps_named(
            generated.get("evaluation_prompt"), generated.get("evaluation_steps")
        )
        check_criteria_steps(endpoint, target, criteria, lambda: report)
    return metric, warnings
