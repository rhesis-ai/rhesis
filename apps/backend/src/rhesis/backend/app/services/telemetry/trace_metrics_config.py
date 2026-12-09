"""A project's trace-metrics setting, and whether its traces need evaluating.

Read on every stored trace (ingest decides whether to queue an evaluation) and on
every evaluation, so it is cached per (organization, project) for
``TRACE_EVAL_CONTEXT_TTL_SECONDS`` (default 60). A change to a project's trace
metrics therefore reaches new traces within that time.
"""

import os
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    CONVERSATION_QUIET_SECONDS_RANGE,
    DEFAULT_CONVERSATION_DEBOUNCE_SECONDS,
    ProjectAttributeKey,
)
from rhesis.backend.app.crud.organization import find_organization
from rhesis.backend.app.crud.project import find_project
from rhesis.backend.app.services.telemetry.trace_settings import sampling_rate
from rhesis.backend.app.utils.ttl_cache import TTLCache


def context_ttl_seconds() -> float:
    return float(os.environ.get("TRACE_EVAL_CONTEXT_TTL_SECONDS", "60"))


_configs = TTLCache(context_ttl_seconds)
_quiet_periods = TTLCache(context_ttl_seconds)


def trace_metrics_config(project: models.Project) -> Dict[str, Any]:
    """Extract trace_metrics config from project attributes.

    The frontend stores ``trace_metrics`` as a plain list of metric-ID
    strings while the evaluation pipeline expects a config dict with
    optional keys ``enabled`` and ``metric_ids``. This function normalises
    both representations into a config dict. The sampling rate is resolved
    separately (``trace_settings.sampling_rate``).

    Returns defaults when attributes are absent or incomplete.
    """
    attrs = project.attributes or {}
    raw = attrs.get(ProjectAttributeKey.TRACE_METRICS.value, {})
    if isinstance(raw, list):
        return {"metric_ids": raw}
    if not isinstance(raw, dict):
        return {}
    return raw


def evaluation_enabled(config: Optional[Dict[str, Any]]) -> bool:
    """The project assigned trace metrics and did not turn evaluation off."""
    return bool(config and config.get("metric_ids") and config.get("enabled") is not False)


def project_trace_metrics_config(
    db: Session, organization_id: str, project_id: str
) -> Optional[Dict[str, Any]]:
    """The project's trace-metrics config, or ``None`` when the project is not found.

    *db* must be bound to the organization (RLS), as every task session is.
    """

    def load() -> Optional[Dict[str, Any]]:
        project = find_project(db, project_id)
        if project is None:
            return None
        org = find_organization(db, organization_id)
        return {**trace_metrics_config(project), "sampling_rate": sampling_rate(project, org)}

    return _configs.get_or_load((str(organization_id), str(project_id)), load)


def default_conversation_quiet_seconds() -> int:
    """The quiet period of a project that sets none, held to the range like any other."""
    low, high = CONVERSATION_QUIET_SECONDS_RANGE
    return min(max(DEFAULT_CONVERSATION_DEBOUNCE_SECONDS, low), high)


def conversation_quiet_seconds(project: models.Project) -> int:
    """How long a conversation must be quiet before its metrics run: the project's own
    ``conversation_quiet_seconds`` within ``CONVERSATION_QUIET_SECONDS_RANGE``, else the
    default."""
    raw = (project.attributes or {}).get(ProjectAttributeKey.CONVERSATION_QUIET_SECONDS.value)
    try:
        seconds = int(raw)
    except (TypeError, ValueError):
        # Held to the range too: a longer countdown is redelivered while it waits.
        return default_conversation_quiet_seconds()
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
