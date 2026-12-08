"""Per-trace usage rows: written from a trace's spans, read in place of them.

Rolling usage up from spans costs a pass over every span of every trace in scope, and the
test runs list did that on every view. ``refresh_trace_usage`` runs the same rollup once,
for the traces whose spans just changed, and stores the result, so a reader sums a few
narrow rows per trace instead.

The rollup is the one in ``crud/usage_sql.py``, not a second copy, so a stored row and a
live rollup of the same spans cannot disagree.
"""

import logging
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple
from uuid import UUID

from sqlalchemy import String, cast, func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.usage_sql import (
    coalesced_input_tokens,
    coalesced_output_tokens,
    coalesced_tokens,
    models_used_rows,
    per_trace_usage_subquery,
)
from rhesis.backend.app.scope import bypass_tenant_filter
from rhesis.backend.app.utils.crud_utils import bulk_delete

logger = logging.getLogger(__name__)

_UPDATED_COLUMNS = (
    "project_id",
    "test_run_id",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "input_cost_usd",
    "output_cost_usd",
    "total_cost_usd",
    "models",
)


def refresh_trace_usage(db: Session, organization_id, trace_ids: Iterable[str]) -> int:
    """Recompute and store the usage row of each trace in *trace_ids*.

    Call it after a trace's spans or enrichment change, in the same transaction. Reads
    only those traces' spans, and drops the row of a trace that has none left.

    Runs under the caller's RLS scope, which must hold the traces' project, as ingest,
    the retention sweep and the migration each bind one project at a time. The ORM
    filter is skipped so the reads do not also depend on the session's ORM scope
    matching it; the explicit organization filter and RLS still apply.

    Returns:
        How many rows were written.
    """
    trace_ids = sorted({str(trace_id) for trace_id in trace_ids})
    if not trace_ids:
        return 0
    org = UUID(str(organization_id))
    T = models.Trace

    with bypass_tenant_filter():
        scope = (T.organization_id == org, T.trace_id.in_(trace_ids), T.deleted_at.is_(None))
        owners = _owners(db, scope)
        base = db.query(T.trace_id, T.attributes).filter(*scope).subquery()
        per_trace = per_trace_usage_subquery(db, base, org)
        totals = db.query(
            per_trace.c.trace_id,
            coalesced_tokens(per_trace).label("total_tokens"),
            coalesced_input_tokens(per_trace).label("input_tokens"),
            coalesced_output_tokens(per_trace).label("output_tokens"),
            per_trace.c.input_cost_usd,
            per_trace.c.output_cost_usd,
            per_trace.c.known_cost_usd,
        ).all()
        pairs: Dict[str, Set[Tuple[str, Optional[str]]]] = defaultdict(set)
        for row in models_used_rows(db, base, org):
            pairs[row.trace_id].add((row.model_name, row.provider))

    rows = [
        {
            "organization_id": org,
            "project_id": owners[row.trace_id][0],
            "test_run_id": owners[row.trace_id][1],
            "trace_id": row.trace_id,
            "total_tokens": int(row.total_tokens or 0),
            "input_tokens": int(row.input_tokens or 0),
            "output_tokens": int(row.output_tokens or 0),
            "input_cost_usd": float(row.input_cost_usd or 0),
            "output_cost_usd": float(row.output_cost_usd or 0),
            "total_cost_usd": None if row.known_cost_usd is None else float(row.known_cost_usd),
            "models": [list(pair) for pair in sorted(pairs[row.trace_id], key=_pair_key)],
        }
        for row in totals
    ]

    gone = set(trace_ids) - {row["trace_id"] for row in rows}
    if gone:
        TU = models.TraceUsage
        bulk_delete(db, TU, [TU.organization_id == org, TU.trace_id.in_(sorted(gone))])
    if not rows:
        return 0

    stmt = pg_insert(models.TraceUsage.__table__).values(rows)
    db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_trace_usage_org_trace",
            set_={
                **{name: stmt.excluded[name] for name in _UPDATED_COLUMNS},
                "updated_at": func.now(),
            },
        )
    )
    return len(rows)


def store_trace_enrichment(
    db: Session,
    organization_id,
    enrichments: Iterable[Tuple[str, UUID, Optional[UUID], dict]],
) -> None:
    """Store each trace's enrichment on its usage row, the one place it is kept.

    *enrichments* holds ``(trace_id, project_id, test_run_id, enriched_data)``. A trace
    without a row yet gets one with zero figures, which ``refresh_trace_usage`` fills in;
    it leaves this column alone.
    """
    rows = [
        {
            "organization_id": UUID(str(organization_id)),
            "project_id": project_id,
            "test_run_id": test_run_id,
            "trace_id": trace_id,
            "enriched_data": enriched_data,
        }
        for trace_id, project_id, test_run_id, enriched_data in enrichments
    ]
    if not rows:
        return
    stmt = pg_insert(models.TraceUsage.__table__).values(rows)
    db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_trace_usage_org_trace",
            set_={"enriched_data": stmt.excluded.enriched_data, "updated_at": func.now()},
        )
    )


def refresh_trace_usage_isolated(
    db: Session, organization_id, trace_ids: Iterable[str]
) -> List[str]:
    """``refresh_trace_usage`` that never fails the caller's transaction.

    Span writes call this, so a trace whose spans break the rollup (a token count that
    is not a number, say) leaves its usage row stale rather than losing the spans being
    written. The batch runs in a savepoint; if it fails, each trace gets its own, so one
    bad trace does not hold back the rest.

    Returns:
        The trace ids that could not be refreshed, each logged.
    """
    trace_ids = sorted({str(trace_id) for trace_id in trace_ids})
    if _refreshed_in_savepoint(db, organization_id, trace_ids):
        return []
    failed = [
        trace_id
        for trace_id in trace_ids
        if not _refreshed_in_savepoint(db, organization_id, [trace_id], log=True)
    ]
    return failed


def _refreshed_in_savepoint(db: Session, organization_id, trace_ids, *, log=False) -> bool:
    try:
        with db.begin_nested():
            refresh_trace_usage(db, organization_id, trace_ids)
        return True
    except Exception:
        if log:
            logger.warning(
                "Could not refresh trace usage for trace %s", trace_ids[0], exc_info=True
            )
        return False


def traces_without_usage(db: Session, organization_id, project_id) -> List[str]:
    """One project's traces that have spans but no usage row."""
    T, TU = models.Trace, models.TraceUsage
    has_row = (
        db.query(TU.id)
        .filter(TU.organization_id == T.organization_id, TU.trace_id == T.trace_id)
        .exists()
    )
    with bypass_tenant_filter():
        rows = (
            db.query(T.trace_id)
            .filter(
                T.organization_id == UUID(str(organization_id)),
                T.project_id == UUID(str(project_id)),
                T.deleted_at.is_(None),
                ~has_row,
            )
            .distinct()
        )
        return sorted(row[0] for row in rows)


def _owners(db: Session, scope) -> Dict[str, Tuple[UUID, Optional[UUID]]]:
    """Each trace's project and test run.

    ``test_run_id`` sits on the spans that carried the test context, usually the roots,
    and a child can arrive before its root. Postgres has no max() for uuid; as text it
    picks the one non-null value.
    """
    T = models.Trace
    rows = (
        db.query(
            T.trace_id,
            func.max(cast(T.project_id, String)).label("project_id"),
            func.max(cast(T.test_run_id, String)).label("test_run_id"),
        )
        .filter(*scope)
        .group_by(T.trace_id)
        .all()
    )
    return {
        row.trace_id: (UUID(row.project_id), UUID(row.test_run_id) if row.test_run_id else None)
        for row in rows
    }


def _pair_key(pair: Tuple[str, Optional[str]]) -> Tuple[str, str]:
    model, provider = pair
    return model, provider or ""


def run_usage_totals(db: Session, run_ids: Sequence, organization_id=None) -> List:
    """Per-run sums of the stored usage rows, one row per run that has any."""
    TU = models.TraceUsage
    return (
        db.query(
            TU.test_run_id.label("run_id"),
            func.coalesce(func.sum(TU.total_tokens), 0).label("total_tokens"),
            func.coalesce(func.sum(TU.input_tokens), 0).label("total_input_tokens"),
            func.coalesce(func.sum(TU.output_tokens), 0).label("total_output_tokens"),
            func.coalesce(func.sum(func.coalesce(TU.total_cost_usd, 0)), 0).label("total_cost_usd"),
            func.coalesce(func.sum(TU.input_cost_usd), 0).label("total_input_cost_usd"),
            func.coalesce(func.sum(TU.output_cost_usd), 0).label("total_output_cost_usd"),
        )
        .filter(*_run_scope(run_ids, organization_id))
        .group_by(TU.test_run_id)
        .all()
    )


def run_model_pairs(
    db: Session, run_ids: Sequence, organization_id=None
) -> List[Tuple[str, str, Optional[str]]]:
    """``(run_id, model, provider as reported)`` for every model the runs' traces used."""
    TU = models.TraceUsage
    rows = (
        db.query(TU.test_run_id, TU.models)
        .filter(*_run_scope(run_ids, organization_id), func.jsonb_array_length(TU.models) > 0)
        .all()
    )
    return [(str(run_id), model, provider) for run_id, pairs in rows for model, provider in pairs]


def _run_scope(run_ids: Sequence, organization_id) -> list:
    TU = models.TraceUsage
    scope = [TU.test_run_id.in_([UUID(str(run_id)) for run_id in run_ids])]
    if organization_id:
        scope.append(TU.organization_id == UUID(str(organization_id)))
    return scope
