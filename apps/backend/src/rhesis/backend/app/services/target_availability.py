"""Which of a project's endpoints give a metric's target something to judge, for the editor.

One grouped query reads each endpoint's newest traces and counts those holding a span the
target picks, matched in SQL as the spans list matches it. ``target_availability`` then
says, per endpoint, whether its settings rule the target out, or whether it was seen.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import TargetAvailability
from rhesis.backend.app.crud.endpoint_report import (
    EndpointTargetCount,
    endpoint_target_counts,
    project_endpoints,
    statement_time_limit,
)
from rhesis.backend.app.schemas.endpoint_report import (
    EndpointReport,
    EndpointTargetAvailability,
    TargetAvailabilityReport,
)
from rhesis.backend.app.services.endpoint_report import (
    DEFAULT_REPORT_DAYS,
    REPORT_TIME_LIMIT_MS,
    REPORT_TRACE_LIMIT,
    endpoint_capabilities,
    mapping_fields,
    query_cancelled,
    required_span_kinds,
    target_availability,
)

logger = logging.getLogger(__name__)

#: The editor lists at most this many of a project's endpoints.
MAX_AVAILABILITY_ENDPOINTS = 20


def _counted(target: Any) -> bool:
    """Whether a target needs its spans counted: a per-span one, or a turn with ``where``.
    A bare turn, the conversation and the run are given by every trace."""
    return required_span_kinds(target) is not None or target.where is not None


def _picked(target: Any) -> Optional[Any]:
    """The SQL keeping the spans the target picks, when it needs counting."""
    if not _counted(target):
        return None
    from rhesis.backend.app.crud.span_target_sql import target_clause

    return target_clause(target)


def _seen(target: Any, count: Optional[EndpointTargetCount]) -> int:
    """Traces holding what the target can judge: only spans the endpoint recorded, for a
    target no response mapping reports (as ``target_availability`` counts them)."""
    if count is None:
        return 0
    return count.matched if mapping_fields(target) else count.recorded


def _entry(
    endpoint: Any,
    target: Any,
    since: datetime,
    count: Optional[EndpointTargetCount],
    partial: bool,
) -> EndpointTargetAvailability:
    traces = count.traces if count else 0
    report = EndpointReport(endpoint_id=endpoint.id, since=since, traces=traces, partial=partial)
    seen = _seen(target, count) if _counted(target) else None
    entry = target_availability(endpoint_capabilities(endpoint), report, target, seen)
    if partial and entry.availability is not TargetAvailability.NOT_POSSIBLE:
        # Not seen only because its traces weren't read: no hint on how to get them.
        entry.hint = None
    return EndpointTargetAvailability(
        endpoint_id=endpoint.id,
        name=endpoint.name,
        availability=entry.availability,
        traces=entry.traces,
        recent_traces=None if partial else traces,
        hint=entry.hint,
    )


def _counts(
    db: Session,
    organization_id: UUID,
    project_id: UUID,
    endpoints: List[Any],
    since: datetime,
    target: Any,
) -> Optional[Dict[str, EndpointTargetCount]]:
    """The counts by endpoint id, or None when the query ran out of time."""
    try:
        # In a savepoint, so a cancelled statement leaves the request's transaction usable.
        with statement_time_limit(db, REPORT_TIME_LIMIT_MS):
            counts = endpoint_target_counts(
                db,
                organization_id,
                project_id,
                [endpoint.id for endpoint in endpoints],
                since,
                REPORT_TRACE_LIMIT,
                _picked(target),
            )
    except OperationalError as error:
        if not query_cancelled(error):
            raise
        logger.warning("target_availability.partial", extra={"project_id": str(project_id)})
        return None
    return {count.endpoint_id: count for count in counts}


def project_target_availability(
    db: Session,
    organization_id: UUID,
    project_id: UUID,
    target: Any,
    days: int = DEFAULT_REPORT_DAYS,
) -> TargetAvailabilityReport:
    """Whether each of the project's endpoints (by name, at most
    ``MAX_AVAILABILITY_ENDPOINTS``) gives ``target`` (an SDK ``Target``) something to judge
    in its newest traces of the last ``days`` days."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    listed = project_endpoints(db, organization_id, project_id, MAX_AVAILABILITY_ENDPOINTS + 1)
    endpoints = listed[:MAX_AVAILABILITY_ENDPOINTS]
    counts = _counts(db, organization_id, project_id, endpoints, since, target)
    partial = counts is None
    return TargetAvailabilityReport(
        since=since,
        endpoints=[
            _entry(endpoint, target, since, (counts or {}).get(str(endpoint.id)), partial)
            for endpoint in endpoints
        ],
        more_endpoints=len(listed) > MAX_AVAILABILITY_ENDPOINTS,
        partial=partial,
    )
