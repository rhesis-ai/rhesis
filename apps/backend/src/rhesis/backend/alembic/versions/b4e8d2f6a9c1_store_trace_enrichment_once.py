"""Store each trace's enrichment once, on its trace_usage row

Ingest wrote the trace's enrichment (cost breakdown, anomalies, metadata) onto every span
row of the trace, and rewrote every stored span whenever another batch of the trace
arrived. The blob grows with the trace's model calls, so a long agent run stored it
hundreds of times. It now lives once per trace, on trace_usage. This moves the newest copy
of each trace's blob there and drops the per-span column.

Revision ID: b4e8d2f6a9c1
Revises: e5b2c8d4f1a7
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "b4e8d2f6a9c1"
down_revision: Union[str, None] = "e5b2c8d4f1a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The newest enriched span of each trace, picked on narrow columns before its blob is read.
# A trace without a usage row gets one (trace_usage's backfill could have missed it); its
# figures are refreshed below.
_MOVE_BLOBS = sa.text("""
    WITH newest AS (
        SELECT DISTINCT ON (trace_id) id
        FROM trace
        WHERE organization_id = CAST(:org_id AS uuid)
          AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
          AND deleted_at IS NULL
          AND processed_at IS NOT NULL
        ORDER BY trace_id, processed_at DESC
    )
    INSERT INTO trace_usage (organization_id, project_id, trace_id, test_run_id, enriched_data)
    SELECT t.organization_id, t.project_id, t.trace_id, t.test_run_id, t.enriched_data
    FROM trace t JOIN newest ON newest.id = t.id
    WHERE t.enriched_data IS NOT NULL AND t.enriched_data <> '{}'::jsonb
    ON CONFLICT (organization_id, trace_id)
    DO UPDATE SET enriched_data = EXCLUDED.enriched_data
    RETURNING trace_id, (xmax = 0) AS inserted
""")

_COPY_BACK = sa.text("""
    UPDATE trace t
    SET enriched_data = tu.enriched_data
    FROM trace_usage tu
    WHERE tu.organization_id = t.organization_id
      AND tu.trace_id = t.trace_id
      AND tu.enriched_data IS NOT NULL
      AND t.organization_id = CAST(:org_id AS uuid)
      AND t.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")


def upgrade() -> None:
    op.add_column("trace_usage", sa.Column("enriched_data", postgresql.JSONB(), nullable=True))

    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        if project_id is None:
            continue  # trace.project_id is NOT NULL
        rows = conn.execute(_MOVE_BLOBS, {"org_id": org_id, "project_id": project_id}).all()
        new = [row.trace_id for row in rows if row.inserted]
        if new:
            _refresh(conn, org_id, new)

    op.drop_column("trace", "enriched_data")


def _refresh(conn, org_id: str, trace_ids: list[str]) -> None:
    """Fill the figures of the usage rows created above, under the bound project."""
    from sqlalchemy.orm import Session

    from rhesis.backend.app.crud.trace_usage import refresh_trace_usage_isolated

    session = Session(bind=conn)
    for start in range(0, len(trace_ids), 500):
        refresh_trace_usage_isolated(session, org_id, trace_ids[start : start + 500])
    session.flush()


def downgrade() -> None:
    op.add_column(
        "trace",
        sa.Column(
            "enriched_data",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=True,
        ),
    )
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        if project_id is None:
            continue
        conn.execute(_COPY_BACK, {"org_id": org_id, "project_id": project_id})
    op.drop_column("trace_usage", "enriched_data")
