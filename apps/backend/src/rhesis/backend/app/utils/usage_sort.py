"""Virtual sort fields for a test run's token and cost totals.

Sibling of ``count_sort.py``. The totals come from the stored per-trace usage rows,
summed per run in a standalone grouped subquery that is joined rather than correlated.

The join produces at most one row per run, so it cannot duplicate the rows being ordered.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import asc, column, desc, func, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Query, Session

MODEL_SORT_FIELD = "model"

# The sort fields the API accepts, which are also what the grid columns are called.
# Names only, no SQL imports: query_validation imports this module at import time, and
# reaching into app.crud from there pulls the whole model layer back through a
# half-initialised query_utils. The expressions are resolved in _sum_expression instead.
VIRTUAL_USAGE_SORT_FIELDS = frozenset(
    {
        "total_tokens",
        "total_input_tokens",
        "total_output_tokens",
        "total_cost_usd",
        "total_input_cost_usd",
        "total_output_cost_usd",
        MODEL_SORT_FIELD,
    }
)


_SUM_COLUMNS = {
    "total_tokens": "total_tokens",
    "total_input_tokens": "input_tokens",
    "total_output_tokens": "output_tokens",
    "total_cost_usd": "total_cost_usd",
    "total_input_cost_usd": "input_cost_usd",
    "total_output_cost_usd": "output_cost_usd",
}


def is_virtual_usage_sort(sort_by: Optional[str]) -> bool:
    return sort_by in VIRTUAL_USAGE_SORT_FIELDS


def model_supports_usage_sort(model, sort_by: str) -> bool:
    """Only the entity traces are stamped against can be ordered by what it spent.

    Asked of the foreign key rather than of the ``traces`` backref, which SQLAlchemy does
    not attach to TestRun until mappers are configured -- and validation can run before
    that, which would reject every usage sort as unsupported.
    """
    if sort_by not in VIRTUAL_USAGE_SORT_FIELDS:
        return False

    from rhesis.backend.app.models.trace import Trace

    table = getattr(model, "__tablename__", None)
    return any(fk.column.table.name == table for fk in Trace.__table__.c.test_run_id.foreign_keys)


def _usage_subquery(sort_by: str, organization_id: Optional[str]):
    """One row per test run, carrying just the figure being sorted on.

    Read from the stored per-trace usage rows (``crud/trace_usage.py``), so ordering the
    organization's runs never reads their spans.
    """
    from rhesis.backend.app.models.trace_usage import TraceUsage

    # Explicit, because the ORM tenant filter does not reach a nested subquery.
    scope = [TraceUsage.test_run_id.isnot(None)]
    if organization_id:
        scope.append(TraceUsage.organization_id == UUID(str(organization_id)))

    if sort_by == MODEL_SORT_FIELD:
        # Alphabetically first, which is the model the grid cell shows before its "+N".
        pair = func.jsonb_array_elements(TraceUsage.models).table_valued(
            column("value", JSONB), name="pair"
        )
        return (
            select(
                TraceUsage.test_run_id.label("test_run_id"),
                func.min(pair.c.value[0].as_string()).label("value"),
            )
            .select_from(TraceUsage)
            .join(pair, true())
            .where(*scope)
            .group_by(TraceUsage.test_run_id)
            .subquery()
        )

    summed = getattr(TraceUsage, _SUM_COLUMNS[sort_by])
    return (
        select(
            TraceUsage.test_run_id.label("test_run_id"),
            # Coalesced so that having traces always yields a number, even when none of
            # them has been priced: total_cost_usd is NULL for a trace nothing could
            # price. The only genuine unknown is a run with no traces at all, which has
            # no row here and picks up its NULL from the outer join.
            func.coalesce(func.sum(func.coalesce(summed, 0)), 0).label("value"),
        )
        .where(*scope)
        .group_by(TraceUsage.test_run_id)
        .subquery()
    )


def apply_virtual_usage_sort(
    query: Query,
    model,
    sort_by: str,
    sort_order: str,
    db: Session,
    organization_id: Optional[str] = None,
) -> Query:
    """Order *query* by a per-run usage total, joined rather than correlated."""
    if not model_supports_usage_sort(model, sort_by):
        return query

    usage = _usage_subquery(sort_by, organization_id)
    ordered = desc(usage.c.value) if sort_order == "desc" else asc(usage.c.value)

    # nullslast so a run with no traces sinks to the bottom either way, rather than
    # leading a "most expensive first" list on Postgres' NULLS FIRST default for DESC.
    # Only a run with no traces reaches this NULL -- see the coalesce in _usage_subquery.
    return query.outerjoin(usage, usage.c.test_run_id == model.id).order_by(ordered.nullslast())
