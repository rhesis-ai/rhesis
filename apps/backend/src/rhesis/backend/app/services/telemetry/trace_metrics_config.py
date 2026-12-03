"""A project's trace-metrics setting, and whether its traces need evaluating.

Read on every stored trace (ingest decides whether to queue an evaluation) and on
every evaluation, so it is cached per (organization, project) for
``TRACE_EVAL_CONTEXT_TTL_SECONDS`` (default 60). A change to a project's trace
metrics therefore reaches new traces within that time.
"""

import hashlib
import logging
import os
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    CONVERSATION_QUIET_SECONDS_RANGE,
    DEFAULT_CONVERSATION_DEBOUNCE_SECONDS,
    ProjectAttributeKey,
    TraceMetricsKey,
)
from rhesis.backend.app.crud.project import find_project
from rhesis.backend.app.utils.ttl_cache import TTLCache

logger = logging.getLogger(__name__)


def context_ttl_seconds() -> float:
    return float(os.environ.get("TRACE_EVAL_CONTEXT_TTL_SECONDS", "60"))


_configs = TTLCache(context_ttl_seconds)
_quiet_periods = TTLCache(context_ttl_seconds)


def trace_metrics_config(project: models.Project) -> Dict[str, Any]:
    """The project's ``trace_metrics`` setting as a dict (``TraceMetricsKey``).

    It is stored either as a plain list of metric ids or as that dict; both read the same.
    """
    attrs = project.attributes or {}
    raw = attrs.get(ProjectAttributeKey.TRACE_METRICS.value, {})
    if isinstance(raw, list):
        return {TraceMetricsKey.METRIC_IDS.value: raw}
    if not isinstance(raw, dict):
        return {}
    return raw


def evaluation_enabled(config: Optional[Dict[str, Any]]) -> bool:
    """The project assigned trace metrics and did not turn evaluation off."""
    return bool(
        config
        and config.get(TraceMetricsKey.METRIC_IDS.value)
        and config.get(TraceMetricsKey.ENABLED.value) is not False
    )


def sampling_rate(config: Dict[str, Any]) -> float:
    """The share of traces evaluated, held to 0..1; 1 when unset or not a number."""
    try:
        rate = float(config.get(TraceMetricsKey.SAMPLING_RATE.value, 1.0))
    except (TypeError, ValueError):
        return 1.0
    return min(max(rate, 0.0), 1.0)


def sampled(config: Dict[str, Any], trace_id: str) -> bool:
    """Whether the trace falls in the sample. Decided by the trace id, so every turn of a
    conversation, and every task that asks, gets the same answer."""
    rate = sampling_rate(config)
    if rate >= 1.0:
        return True
    bucket = int.from_bytes(hashlib.sha256(str(trace_id).encode()).digest()[:8], "big")
    return bucket / 2**64 < rate


def evaluates(config: Optional[Dict[str, Any]], trace_id: str) -> bool:
    """The project evaluates this trace: evaluation is on and the trace is in the sample."""
    return evaluation_enabled(config) and sampled(config, trace_id)


def meeting_filter(
    db: Session, config: Dict[str, Any], root_spans: List[models.Trace]
) -> List[models.Trace]:
    """The root spans that meet the project's filter, in one query; all of them without one."""
    if not root_spans:
        return root_spans
    conditions = config.get(TraceMetricsKey.FILTER.value)
    if not conditions or not isinstance(conditions, list):
        return root_spans
    from rhesis.backend.app.crud.span_target_sql import condition_clause
    from rhesis.sdk.metrics.conditions import conditions as parse_conditions

    try:
        parsed = parse_conditions(conditions)
    except ValueError:
        logger.warning("Ignoring a trace_metrics filter that can't be read: %r", conditions)
        return root_spans
    meeting = {
        row.id
        for row in db.query(models.Trace.id).filter(
            models.Trace.id.in_([span.id for span in root_spans]),
            *(condition_clause(models.Trace, condition) for condition in parsed),
        )
    }
    return [span for span in root_spans if span.id in meeting]


def produced_by_test_run(root_span: models.Trace) -> bool:
    """The trace came from a test run, which judges it with its own metrics."""
    return root_span.test_run_id is not None or root_span.test_result_id is not None


def project_trace_metrics_config(
    db: Session, organization_id: str, project_id: str
) -> Optional[Dict[str, Any]]:
    """The project's trace-metrics config, or ``None`` when the project is not found.

    *db* must be bound to the organization (RLS), as every task session is.
    """

    def load() -> Optional[Dict[str, Any]]:
        project = find_project(db, project_id)
        return None if project is None else dict(trace_metrics_config(project))

    return _configs.get_or_load((str(organization_id), str(project_id)), load)


def conversation_quiet_seconds(project: models.Project) -> int:
    """How long a conversation must be quiet before its metrics run: the project's own
    ``conversation_quiet_seconds`` within ``CONVERSATION_QUIET_SECONDS_RANGE``, else the
    default."""
    raw = (project.attributes or {}).get(ProjectAttributeKey.CONVERSATION_QUIET_SECONDS.value)
    try:
        seconds = int(raw)
    except (TypeError, ValueError):
        seconds = DEFAULT_CONVERSATION_DEBOUNCE_SECONDS
    # The default is held to the range too: a longer countdown is redelivered while it waits.
    low, high = CONVERSATION_QUIET_SECONDS_RANGE
    return min(max(seconds, low), high)


def project_conversation_quiet_seconds(db: Session, organization_id: str, project_id: str) -> int:
    """``conversation_quiet_seconds`` of the project, cached like its trace-metrics config."""

    def load() -> int:
        project = find_project(db, project_id)
        if project is None:
            return DEFAULT_CONVERSATION_DEBOUNCE_SECONDS
        return conversation_quiet_seconds(project)

    return _quiet_periods.get_or_load((str(organization_id), str(project_id)), load)
