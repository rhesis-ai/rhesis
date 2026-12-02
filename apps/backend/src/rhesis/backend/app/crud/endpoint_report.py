"""SQL for the endpoint report: an endpoint's newest traces, and what their spans hold.

An endpoint's traces are those whose root span carries its ``endpoint.id`` (every Rhesis
invocation writes it), plus traces linked to a test result run against it, which covers SDK
endpoints whose own spans don't carry the attribute.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterator, List, Optional
from uuid import UUID

from sqlalchemy import (
    Text,
    and_,
    cast,
    column,
    func,
    literal,
    select,
    text,
    true,
    union_all,
    values,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    ENDPOINT_ID_SPAN_ATTRIBUTE,
    REPORTED_ATTRIBUTE_PREFIX,
    REPORTED_SPAN_SOURCE,
    AISpanAttributes,
)
from rhesis.backend.app.crud.span_sql import (
    indexed_attribute_text,
    span_breakdown_entry,
    span_cost_expr,
    span_is_root_expr,
    span_name_field_expr,
    span_token_columns,
)
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.schemas import StatusCode

_SET_STATUSES = (StatusCode.OK.value, StatusCode.ERROR.value)


@contextmanager
def statement_time_limit(db: Session, milliseconds: int) -> Iterator[None]:
    """Cancel any statement in the block that runs past ``milliseconds``, then put the
    previous limit back, on success and on an error alike.

    The block runs in its own savepoint, so a cancelled statement rolls only that back and
    the caller's transaction stays usable. The limit is put back after the savepoint ends,
    not left to its rollback: a ``set_config(..., true)`` outlives a released savepoint."""
    previous = db.execute(text("SELECT current_setting('statement_timeout')")).scalar()
    try:
        with db.begin_nested():
            set_statement_time_limit(db, milliseconds)
            yield
    finally:
        db.execute(
            text("SELECT set_config('statement_timeout', :limit, true)"), {"limit": previous}
        )


def set_statement_time_limit(db: Session, milliseconds: int) -> None:
    """Change the limit inside ``statement_time_limit``, such as to the time a deadline
    leaves."""
    db.execute(
        text("SELECT set_config('statement_timeout', :limit, true)"),
        {"limit": f"{max(milliseconds, 1)}ms"},
    )


def _span_source(trace) -> Any:
    """Where the span came from: ``reported`` for one the response mapping reported."""
    return trace.attributes.op("->>", return_type=Text)(literal(AISpanAttributes.SPAN_SOURCE, Text))


def _scope(organization_id: UUID, project_id: UUID) -> list:
    trace = models.Trace
    return [
        trace.organization_id == organization_id,
        trace.project_id == project_id,
        trace.deleted_at.is_(None),
    ]


def _names_endpoint(endpoint: Any) -> Any:
    """A root span names ``endpoint`` (an id, or a column of ids) in its attributes.

    Compared as text, which ``ix_trace_endpoint_id`` serves. Under row-level security the
    planner can't use the GIN index for ``@>`` (not leakproof), so a containment read
    every root span of the project."""
    endpoint_id = indexed_attribute_text(models.Trace.attributes, ENDPOINT_ID_SPAN_ATTRIBUTE)
    if isinstance(endpoint, UUID):
        return endpoint_id == str(endpoint)
    return endpoint_id == cast(endpoint, Text)


def newest_endpoint_traces(
    organization_id: UUID,
    project_id: UUID,
    endpoint: Any,
    since: datetime,
    limit: int,
    correlate: Optional[Any] = None,
) -> Any:
    """The ids of the endpoint's newest traces started since ``since``, newest first, as a
    statement. ``endpoint`` is an id, or a column of ``correlate`` for a LATERAL join over
    several endpoints.

    Two arms joined by UNION ALL, so each uses its own index: root spans carrying the
    endpoint's id (the GIN index on ``attributes``), and root spans of test runs against the
    endpoint (``idx_trace_test_run``). An OR of the two scans every root span instead."""
    trace = models.Trace
    roots = [
        *_scope(organization_id, project_id),
        # Roots as the span tree has them, as the project preview reads them: a span whose
        # parent isn't stored counts.
        span_is_root_expr(trace),
        trace.start_time >= since,
    ]
    invoked = select(trace.trace_id, trace.start_time).where(*roots, _names_endpoint(endpoint))
    tested = (
        select(trace.trace_id, trace.start_time)
        .join(models.TestRun, trace.test_run_id == models.TestRun.id)
        .join(
            models.TestConfiguration,
            models.TestRun.test_configuration_id == models.TestConfiguration.id,
        )
        .where(
            *roots,
            trace.test_result_id.isnot(None),
            models.TestConfiguration.endpoint_id == endpoint,
        )
    )
    if correlate is not None:
        invoked, tested = invoked.correlate(correlate), tested.correlate(correlate)
    both = union_all(invoked, tested).subquery("endpoint_roots")
    return (
        select(both.c.trace_id)
        .group_by(both.c.trace_id)
        .order_by(func.max(both.c.start_time).desc())
        .limit(limit)
    )


def newest_endpoint_trace_ids(
    db: Session,
    organization_id: UUID,
    project_id: UUID,
    endpoint_id: UUID,
    since: datetime,
    limit: int,
) -> List[str]:
    """The ids of the endpoint's newest traces started since ``since``, newest first."""
    statement = newest_endpoint_traces(organization_id, project_id, endpoint_id, since, limit)
    return list(db.execute(statement).scalars())


def project_endpoints(
    db: Session, organization_id: UUID, project_id: UUID, limit: int
) -> List[models.Endpoint]:
    """The project's live endpoints by name, at most ``limit``."""
    endpoint = models.Endpoint
    statement = (
        select(endpoint)
        .where(
            endpoint.organization_id == organization_id,
            endpoint.project_id == project_id,
            endpoint.deleted_at.is_(None),
        )
        .order_by(endpoint.name, endpoint.id)
        .limit(limit)
    )
    return list(db.execute(statement).scalars())


@dataclass(frozen=True)
class EndpointTargetCount:
    """What one endpoint's newest traces hold of a target."""

    endpoint_id: str
    traces: int
    """The endpoint's traces read."""
    matched: int
    """Traces holding a span the target picks."""
    recorded: int
    """Traces holding such a span that the endpoint recorded, not one it reported."""


def _newest_traces_by_endpoint(
    organization_id: UUID,
    project_id: UUID,
    endpoint_ids: List[UUID],
    since: datetime,
    limit: int,
) -> Any:
    """Each endpoint's newest ``limit`` traces since ``since``: ``newest_endpoint_traces`` run
    once per endpoint in a LATERAL join, so each endpoint's arms use their indexes and only
    its own traces are sorted."""
    endpoints = values(column("endpoint_id", PG_UUID(as_uuid=True)), name="endpoints").data(
        [(endpoint_id,) for endpoint_id in endpoint_ids]
    )
    newest = newest_endpoint_traces(
        organization_id, project_id, endpoints.c.endpoint_id, since, limit, correlate=endpoints
    ).lateral("newest")
    return (
        select(cast(endpoints.c.endpoint_id, Text).label("endpoint_id"), newest.c.trace_id)
        .select_from(endpoints)
        .join(newest, true())
        .subquery("recent")
    )


def endpoint_target_counts(
    db: Session,
    organization_id: UUID,
    project_id: UUID,
    endpoint_ids: List[UUID],
    since: datetime,
    limit: int,
    picked: Optional[Any] = None,
) -> List[EndpointTargetCount]:
    """For each endpoint, its newest ``limit`` traces since ``since``, and how many hold a
    span ``picked`` keeps (a target's clause over ``trace``), in one grouped query. Without
    ``picked`` only the traces are counted."""
    if not endpoint_ids:
        return []
    recent = _newest_traces_by_endpoint(organization_id, project_id, endpoint_ids, since, limit)
    traces = func.count(func.distinct(recent.c.trace_id))
    if picked is None:
        statement = select(recent.c.endpoint_id, traces, literal(0), literal(0)).group_by(
            recent.c.endpoint_id
        )
    else:
        trace = models.Trace
        reported = func.coalesce(_span_source(trace) == REPORTED_SPAN_SOURCE, False)
        matched = func.count(func.distinct(trace.trace_id))
        statement = (
            select(
                recent.c.endpoint_id,
                traces,
                matched.filter(picked),
                matched.filter(and_(picked, ~reported)),
            )
            .select_from(recent)
            .outerjoin(
                trace,
                and_(trace.trace_id == recent.c.trace_id, *_scope(organization_id, project_id)),
            )
            .group_by(recent.c.endpoint_id)
        )
    return [EndpointTargetCount(*row) for row in db.execute(statement).all()]


@dataclass(frozen=True)
class SpanGroup:
    """The spans of one kind and name in a set of traces."""

    kind: str
    name: str
    spans: int
    reported: int
    timed: int
    with_status: int
    with_tokens: int
    with_cost: int
    trace_ids: List[str]
    recorded_trace_ids: List[str]
    """Traces holding a span of this group the endpoint recorded, not one it reported."""


def span_groups(
    db: Session, organization_id: UUID, project_id: UUID, trace_ids: List[str]
) -> List[SpanGroup]:
    """The spans of ``trace_ids`` grouped by kind and name."""
    if not trace_ids:
        return []
    trace = models.Trace
    reported = func.coalesce(_span_source(trace) == REPORTED_SPAN_SOURCE, False)
    _, _, total_tokens = span_token_columns()
    cost = span_cost_expr(span_breakdown_entry())
    name = span_name_field_expr()

    def counted(condition: Any) -> Any:
        return func.count().filter(condition)

    statement = (
        select(
            trace.span_type,
            name,
            func.count(),
            counted(reported),
            counted(~reported),
            counted(trace.status_code.in_(_SET_STATUSES)),
            counted(total_tokens.isnot(None)),
            counted(cost.isnot(None)),
            func.array_agg(func.distinct(trace.trace_id)),
            func.array_agg(func.distinct(trace.trace_id)).filter(~reported),
        )
        .where(*_scope(organization_id, project_id), trace.trace_id.in_(trace_ids))
        .group_by(trace.span_type, name)
    )
    rows = db.execute(statement).all()
    return [SpanGroup(*row[:-1], recorded_trace_ids=row[-1] or []) for row in rows]


def reported_keys(
    db: Session, organization_id: UUID, project_id: UUID, trace_ids: List[str], limit: int
) -> List[str]:
    """The ``rhesis.reported.*`` attribute keys on the invocation spans of ``trace_ids``."""
    if not trace_ids:
        return []
    trace = models.Trace
    keys = func.jsonb_object_keys(trace.attributes).table_valued("key").render_derived()
    statement = (
        select(keys.c.key)
        .select_from(trace)
        .join(keys, literal(True))
        .where(
            *_scope(organization_id, project_id),
            trace.trace_id.in_(trace_ids),
            trace.span_type == AIAttributes.OPERATION_ENDPOINT_INVOKE,
            keys.c.key.startswith(REPORTED_ATTRIBUTE_PREFIX, autoescape=True),
        )
        .distinct()
        .order_by(keys.c.key)
        .limit(limit)
    )
    return list(db.execute(statement).scalars())
