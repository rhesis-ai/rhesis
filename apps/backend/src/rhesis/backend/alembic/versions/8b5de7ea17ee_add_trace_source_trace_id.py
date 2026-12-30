"""Add trace.source_trace_id, the trace id a moved turn arrived with

A turn of a conversation can arrive under a trace id of its own. Ingest moves it onto the
conversation's trace and keeps the old id in its attributes (``rhesis.otlp.source_trace_id``).
The column makes a turn quick to find by that id: under row-level security the planner can't
use the GIN index on ``attributes`` for ``@>`` (it isn't leakproof), so each lookup read the
whole table. The index holds only the spans that moved.

Turns that moved before get the column from the attribute. Exporters can set the attribute
too, so anything but a trace id is left out.

The column is nullable, so adding it rewrites nothing. The ALTER commits before the backfill,
which walks every tenant scope and commits a batch of traces at a time (``autocommit_block()``),
so ingest isn't blocked. The index builds CONCURRENTLY. A rerun only does what's left.

Revision ID: 8b5de7ea17ee
Revises: d7b2e4f81c36
Create Date: 2026-12-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.idempotency import column_exists
from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "8b5de7ea17ee"
down_revision: Union[str, None] = "d7b2e4f81c36"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = "ix_trace_source_trace_id"
_BATCH_SIZE = 500
_LOCK_TIMEOUT = "120s"

_PENDING = """organization_id = CAST(:org_id AS uuid)
  AND project_id = CAST(:project_id AS uuid)
  AND source_trace_id IS NULL
  AND attributes ->> 'rhesis.otlp.source_trace_id' ~ '^[0-9a-f]{32}$'"""

_PENDING_TRACES = sa.text(f"SELECT DISTINCT trace_id FROM trace WHERE {_PENDING}")

_FILL = sa.text(f"""
UPDATE trace SET source_trace_id = attributes ->> 'rhesis.otlp.source_trace_id'
WHERE {_PENDING} AND trace_id = ANY(CAST(:trace_ids AS text[]))
""")

_UNBIND = sa.text("""
    SELECT set_config('app.current_organization', '', false),
           set_config('app.current_project', '', false)
""")


def _backfill(conn) -> None:
    """Fill the column of every project's moved spans, on a connection that commits each
    statement: the scope is bound for the session, and blanked again at the end."""
    try:
        for org_id, project_id in iter_tenant_scopes(conn, local=False):
            # trace.project_id is NOT NULL: the org-only scope holds no spans.
            if project_id is None:
                continue
            scope = {"org_id": org_id, "project_id": project_id}
            trace_ids = [row[0] for row in conn.execute(_PENDING_TRACES, scope)]
            for start in range(0, len(trace_ids), _BATCH_SIZE):
                batch = trace_ids[start : start + _BATCH_SIZE]
                conn.execute(_FILL, {**scope, "trace_ids": batch})
    finally:
        conn.execute(_UNBIND)


def _create_index(conn) -> None:
    # A failed CONCURRENTLY build leaves an INVALID index, which IF NOT EXISTS would keep.
    invalid = conn.execute(
        sa.text(
            "SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            "WHERE NOT i.indisvalid AND c.relname = :name"
        ),
        {"name": _INDEX},
    ).first()
    if invalid:
        op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{_INDEX}"')
    op.execute(
        f'CREATE INDEX CONCURRENTLY IF NOT EXISTS "{_INDEX}" ON trace (source_trace_id) '
        "WHERE source_trace_id IS NOT NULL"
    )


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    if not column_exists(conn, "trace", "source_trace_id"):
        op.add_column("trace", sa.Column("source_trace_id", sa.String(32), nullable=True))

    # Entering the block commits the ALTER, so its lock isn't held through the backfill.
    with op.get_context().autocommit_block():
        conn = op.get_bind()
        # SET LOCAL ended with the transaction.
        conn.execute(sa.text(f"SET lock_timeout = '{_LOCK_TIMEOUT}'"))
        try:
            _backfill(conn)
        finally:
            conn.execute(sa.text("RESET lock_timeout"))
        _create_index(conn)


def downgrade() -> None:
    op.drop_column("trace", "source_trace_id")  # and its index
