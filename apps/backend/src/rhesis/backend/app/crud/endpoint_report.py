"""SQL for the endpoint report: an endpoint's newest traces, and what their spans hold.

An endpoint's traces are those whose root span carries its ``endpoint.id`` (every Rhesis
invocation writes it), plus traces linked to a test result run against it, which covers SDK
endpoints whose own spans don't carry the attribute.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterator, List
from uuid import UUID

from sqlalchemy import Text, and_, case, func, literal, or_, select, text
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    ENDPOINT_ID_SPAN_ATTRIBUTE,
    REPORTED_ATTRIBUTE_PREFIX,
    REPORTED_SPAN_SOURCE,
    AISpanAttributes,
)
from rhesis.backend.app.crud.span_sql import (
    span_breakdown_entry,
    span_cost_expr,
    span_token_columns,
)
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.schemas import StatusCode

#: The attributes holding a span's name, ahead of its span name, as metric targets read it.
_NAME_KEYS = (AISpanAttributes.TOOL_NAME, AISpanAttributes.AGENT_NAME, AISpanAttributes.MODEL_NAME)
_JSONB_STRING = "string"
_SET_STATUSES = (StatusCode.OK.value, StatusCode.ERROR.value)


@contextmanager
def statement_time_limit(db: Session, milliseconds: int) -> Iterator[None]:
    """Cancel any statement in the block that runs past ``milliseconds``.

    Use it inside a savepoint (``db.begin_nested()``): on success the previous limit is put
    back; on an error the savepoint's rollback puts it back."""
    previous = db.execute(text("SELECT current_setting('statement_timeout')")).scalar()
    db.execute(
        text("SELECT set_config('statement_timeout', :limit, true)"),
        {"limit": f"{milliseconds}ms"},
    )
    yield
    db.execute(text("SELECT set_config('statement_timeout', :limit, true)"), {"limit": previous})


def _span_name_expr() -> Any:
    """The ``name`` a metric target reads: the first of the tool, agent or model name that
    is a non-empty string, else the span name."""
    trace = models.Trace

    def named(key: str) -> Any:
        value = trace.attributes.op("->")(literal(key, Text))
        as_text = trace.attributes.op("->>", return_type=Text)(literal(key, Text))
        return case((and_(func.jsonb_typeof(value) == _JSONB_STRING, as_text != ""), as_text))

    return func.coalesce(*(named(key) for key in _NAME_KEYS), trace.span_name)


def _scope(organization_id: UUID, project_id: UUID) -> list:
    trace = models.Trace
    return [
        trace.organization_id == organization_id,
        trace.project_id == project_id,
        trace.deleted_at.is_(None),
    ]


def newest_endpoint_trace_ids(
    db: Session,
    organization_id: UUID,
    project_id: UUID,
    endpoint_id: UUID,
    since: datetime,
    limit: int,
) -> List[str]:
    """The ids of the endpoint's newest traces started since ``since``, newest first."""
    trace = models.Trace
    linked_results = (
        select(models.TestResult.id)
        .join(
            models.TestConfiguration,
            models.TestResult.test_configuration_id == models.TestConfiguration.id,
        )
        .where(models.TestConfiguration.endpoint_id == endpoint_id)
    )
    statement = (
        select(trace.trace_id)
        .where(
            *_scope(organization_id, project_id),
            trace.parent_span_id.is_(None),
            trace.start_time >= since,
            or_(
                trace.attributes.contains({ENDPOINT_ID_SPAN_ATTRIBUTE: str(endpoint_id)}),
                trace.test_result_id.in_(linked_results),
            ),
        )
        .group_by(trace.trace_id)
        .order_by(func.max(trace.start_time).desc())
        .limit(limit)
    )
    return list(db.execute(statement).scalars())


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


def span_groups(
    db: Session, organization_id: UUID, project_id: UUID, trace_ids: List[str]
) -> List[SpanGroup]:
    """The spans of ``trace_ids`` grouped by kind and name."""
    if not trace_ids:
        return []
    trace = models.Trace
    source = trace.attributes.op("->>", return_type=Text)(
        literal(AISpanAttributes.SPAN_SOURCE, Text)
    )
    reported = func.coalesce(source == REPORTED_SPAN_SOURCE, False)
    _, _, total_tokens = span_token_columns()
    cost = span_cost_expr(span_breakdown_entry())
    name = _span_name_expr()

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
        )
        .where(*_scope(organization_id, project_id), trace.trace_id.in_(trace_ids))
        .group_by(trace.span_type, name)
    )
    return [SpanGroup(*row) for row in db.execute(statement).all()]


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
