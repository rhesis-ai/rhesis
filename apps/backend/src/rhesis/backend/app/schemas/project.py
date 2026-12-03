import datetime
from typing import Any, Dict, List, Optional

from pydantic import UUID4, field_validator

from rhesis.backend.app.constants import ProjectAttributeKey, TraceMetricsKey
from rhesis.backend.app.schemas.base import Base, ServerIdentity
from rhesis.backend.app.schemas.tag import TagRead
from rhesis.backend.app.schemas.user import UserReference


def check_trace_metrics(raw: Any) -> None:
    """Raise ``ValueError`` for a ``trace_metrics`` setting evaluation can't follow: a
    sampling rate outside 0..1, or a filter condition a metric target wouldn't accept."""
    if not isinstance(raw, dict):
        return
    rate = raw.get(TraceMetricsKey.SAMPLING_RATE.value)
    if rate is not None and (
        isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 <= rate <= 1
    ):
        raise ValueError("trace_metrics.sampling_rate is a number from 0 to 1")
    conditions = raw.get(TraceMetricsKey.FILTER.value)
    if conditions is None or conditions == []:
        return
    if not isinstance(conditions, list):
        raise ValueError("trace_metrics.filter is a list of conditions")
    # The SDK's metrics are only needed once a filter is set.
    from rhesis.sdk.metrics.conditions import conditions as parse_conditions

    parse_conditions(conditions)


# Project schemas
class ProjectBase(Base):
    name: str
    description: Optional[str] = None
    is_active: Optional[bool] = True
    user_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    icon: Optional[str] = None
    status_id: Optional[UUID4] = None
    attributes: Optional[Dict[str, Any]] = None


class _ChecksTraceMetrics(Base):
    # Only on writes: a stored setting a later SDK reads stricter must not break reads.
    @field_validator("attributes", check_fields=False)
    @classmethod
    def _trace_metrics(cls, attributes: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        check_trace_metrics((attributes or {}).get(ProjectAttributeKey.TRACE_METRICS.value))
        return attributes


class ProjectCreate(ProjectBase, _ChecksTraceMetrics):
    pass


class ProjectUpdate(ProjectBase, _ChecksTraceMetrics):
    name: Optional[str] = None


class Project(ProjectBase, ServerIdentity):
    id: UUID4
    created_at: Optional[datetime.datetime] = None
    updated_at: Optional[datetime.datetime] = None


# The detailed model with expanded relations. user/organization/status: unused, excluded.
class ProjectDetail(Project):
    name: Optional[str] = None
    tags: Optional[List[TagRead]] = None
    owner: Optional[UserReference] = None
