"""One row per trace, for the insights `trace` entity.

Unlike the other entities this is not a database view: tokens and cost come from the
trace's stored usage row (crud/trace_usage.py), so insights reports the same figure for
a trace as the test runs list and GET /telemetry/metrics. The trace's own fields come
from its first root span, which is the canonical one when a trace has several.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import and_, case, func
from sqlalchemy.orm import Session

from rhesis.backend.app import models


def trace_stats(
    db: Session, start_date: Optional[datetime] = None, end_date: Optional[datetime] = None
):
    T = models.Trace
    spans = db.query(T).filter(T.deleted_at.is_(None))
    # The window has to apply here: Postgres can't push a filter on the outer query
    # down through the per-trace DISTINCT ON and GROUP BY, so every query would
    # otherwise collapse the project's whole span history.
    if start_date is not None:
        spans = spans.filter(T.start_time >= start_date)
    if end_date is not None:
        spans = spans.filter(T.start_time <= end_date)
    spans = spans.subquery("trace_spans")

    roots = (
        db.query(
            spans.c.trace_id,
            spans.c.organization_id,
            spans.c.project_id,
            spans.c.environment,
            spans.c.start_time,
            spans.c.duration_ms,
            spans.c.span_name,
            spans.c.test_run_id,
        )
        .filter(spans.c.parent_span_id.is_(None))
        .distinct(spans.c.trace_id)
        .order_by(spans.c.trace_id, spans.c.start_time)
        .subquery("trace_roots")
    )
    errors = (
        db.query(
            spans.c.trace_id,
            func.bool_or(spans.c.status_code == "ERROR").label("has_error"),
        )
        .group_by(spans.c.trace_id)
        .subquery("trace_errors")
    )
    TU = models.TraceUsage
    TR, TC, E = models.TestRun, models.TestConfiguration, models.Endpoint
    return (
        db.query(
            roots.c.trace_id,
            roots.c.organization_id,
            roots.c.project_id,
            roots.c.environment,
            roots.c.start_time,
            roots.c.duration_ms,
            roots.c.span_name.label("operation"),
            errors.c.has_error,
            case((errors.c.has_error, 1), else_=0).label("error_flag"),
            roots.c.test_run_id,
            TR.name.label("test_run_name"),
            TC.endpoint_id,
            E.name.label("endpoint_name"),
            # A trace whose usage row could not be written counts as zero, not as absent.
            func.coalesce(TU.total_tokens, 0).label("tokens"),
            func.coalesce(TU.input_tokens, 0).label("input_tokens"),
            func.coalesce(TU.output_tokens, 0).label("output_tokens"),
            func.coalesce(TU.total_cost_usd, 0.0).label("cost_usd"),
        )
        .join(errors, errors.c.trace_id == roots.c.trace_id)
        .outerjoin(
            TU,
            and_(
                TU.organization_id == roots.c.organization_id,
                TU.trace_id == roots.c.trace_id,
            ),
        )
        .outerjoin(TR, TR.id == roots.c.test_run_id)
        .outerjoin(TC, TC.id == TR.test_configuration_id)
        .outerjoin(E, E.id == TC.endpoint_id)
        .subquery("trace_stats")
    )
