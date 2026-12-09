"""Trace retention and evaluation sampling, resolved from project, organization and plan.

Both are set at two levels. A project's own value (in ``Project.attributes``) wins,
else the organization's (``organization_settings.traces``), else the default:
the plan's retention and judging every trace.

Retention is also capped: no level can keep traces longer than the plan allows
(``QuotaPolicy.trace_retention_days``), or ``TRACE_RETENTION_DAYS`` where the deployment
sets it, and a project never keeps them longer than its organization.
"""

import hashlib
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.config.settings import (
    TraceRetentionSettings,
    get_trace_retention_settings,
)
from rhesis.backend.app.constants import ProjectAttributeKey
from rhesis.backend.app.crud.project import find_project, list_project_attributes
from rhesis.backend.app.crud.telemetry import count_traces_with_spans_before
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.quota import QuotaRegistry
from rhesis.backend.app.schemas.organization_settings import MAX_TRACE_RETENTION_DAYS
from rhesis.backend.app.scope import bypass_tenant_filter

DEFAULT_SAMPLING_RATE = 1.0


def _positive_int(raw) -> Optional[int]:
    if isinstance(raw, bool):
        return None
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return None
    return min(days, MAX_TRACE_RETENTION_DAYS) if days > 0 else None


def _rate(raw) -> Optional[float]:
    if isinstance(raw, bool):
        return None
    try:
        rate = float(raw)
    except (TypeError, ValueError):
        return None
    return min(rate, 1.0) if rate > 0 else None


def retention_cap_days(org: models.Organization, override_days: Optional[int]) -> Optional[int]:
    """The longest retention this org may choose: the deployment's ``TRACE_RETENTION_DAYS``
    (*override_days*), else the plan's. ``None`` means no limit."""
    if override_days is not None:
        return override_days
    return QuotaRegistry.get_policy(org).trace_retention_days


def retention_limits(org: models.Organization) -> dict:
    """The longest window anyone in *org* may choose, and the one that applies when
    nobody chooses: the cap, where the deployment runs the plan sweep."""
    settings = get_trace_retention_settings()
    cap = retention_cap_days(org, settings.override_days)
    return {
        "trace_retention_max_days": cap,
        "trace_retention_default_days": cap if settings.enabled else None,
    }


def retention_over_cap(org: models.Organization, days: Optional[int]) -> Optional[int]:
    """The cap *days* exceeds, ``None`` when it fits."""
    cap = retention_cap_days(org, get_trace_retention_settings().override_days)
    return cap if days is not None and cap is not None and days > cap else None


def org_retention_days(org: models.Organization) -> Optional[int]:
    """The retention the organization chose, ``None`` when it chose none."""
    return _positive_int(org.settings.traces.retention_days)


def project_retention_days(project: models.Project) -> Optional[int]:
    """The retention the project chose, ``None`` when it inherits its organization's."""
    attrs = project.attributes or {}
    return _positive_int(attrs.get(ProjectAttributeKey.TRACE_RETENTION_DAYS.value))


def sampling_rate(project: models.Project, org: Optional[models.Organization]) -> float:
    """Share of the project's traces its trace metrics judge: the project's, else the
    organization's, else every trace."""
    for raw in (
        (project.attributes or {}).get(ProjectAttributeKey.TRACE_SAMPLING_RATE.value),
        org.settings.traces.sampling_rate if org is not None else None,
    ):
        rate = _rate(raw)
        if rate is not None:
            return rate
    return DEFAULT_SAMPLING_RATE


def sampled_in(trace_id: str, rate: float) -> bool:
    """Whether a trace is judged at *rate*, decided by its id.

    A hash rather than a random roll, so every turn of a conversation and the
    conversation itself (one trace id) are judged or skipped together, and a retry
    gets the same answer.
    """
    if rate >= 1.0:
        return True
    bucket = int.from_bytes(hashlib.sha256(trace_id.encode()).digest()[:8], "big")
    return bucket / 2**64 < rate


def sweep_window(
    *,
    cap: Optional[int],
    org_days: Optional[int],
    project_days: Optional[int],
    operator_enabled: bool,
) -> Optional[tuple[int, bool]]:
    """How many days the retention sweep keeps one project's traces, and whether that
    window was chosen in the UI. ``None`` when the sweep leaves the project alone.

    A window the org or project chose always applies, held to *cap*: choosing one is
    asking for deletion, so it needs no ``TRACE_RETENTION_ENABLED``. Without one, the
    plan's window applies only when the deployment turned the sweep on.
    """
    chosen = min((d for d in (org_days, project_days) if d is not None), default=None)
    if chosen is not None:
        return (chosen if cap is None else min(chosen, cap)), True
    if operator_enabled and cap is not None:
        return cap, False
    return None


def sweep_scopes(
    db: Session,
    org: models.Organization,
    *,
    org_days: Optional[int],
    project: Optional[models.Project] = None,
    project_days: Optional[int] = None,
    settings: Optional[TraceRetentionSettings] = None,
) -> Iterator[tuple[Optional[UUID], int, bool]]:
    """Yield ``(project_id, days, chosen)`` for each scope the sweep touches, with *db*
    bound to that project while the caller handles it. The caller holds
    ``bypass_tenant_filter``.

    With *project*, only that project, at *project_days*. Otherwise each project at its
    own window, then the traces with no project. One project at a time because
    ``project_isolation`` is restrictive: an org-wide session sees no project's traces.
    """
    settings = settings or get_trace_retention_settings()
    cap = retention_cap_days(org, settings.override_days)
    if project is not None:
        scopes = [(project.id, project_days)]
    else:
        projects = list_project_attributes(db, str(org.id))
        scopes = [(p.id, project_retention_days(p)) for p in projects] + [(None, None)]
    for project_id, days in scopes:
        window = sweep_window(
            cap=cap, org_days=org_days, project_days=days, operator_enabled=settings.enabled
        )
        if window is None:
            continue
        if project_id is None:
            yield None, *window
            continue
        with temporary_project_scope(db, str(org.id), "", str(project_id)):
            yield project_id, *window


def retention_preview(
    db: Session,
    org: models.Organization,
    retention_days: Optional[int],
    project_id: Optional[UUID] = None,
) -> Optional[int]:
    """Traces the next sweep deletes if *retention_days* is chosen for the project, or
    with no project for the organization. ``None`` for a project *db* can't see."""
    project = None
    if project_id is not None:
        project = find_project(db, str(project_id))
        if project is None:
            return None
    now = datetime.now(timezone.utc)
    if project is None:
        windows = {"org_days": retention_days}
    else:
        windows = {"org_days": org_retention_days(org), "project": project}
        windows["project_days"] = retention_days
    with bypass_tenant_filter():
        return sum(
            count_traces_with_spans_before(db, str(org.id), pid, now - timedelta(days=days))
            for pid, days, _chosen in sweep_scopes(db, org, **windows)
        )
