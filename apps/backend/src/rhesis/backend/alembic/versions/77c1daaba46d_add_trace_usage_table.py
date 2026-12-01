"""Add the trace_usage table and fill it from the stored spans.

One row per trace with its token and cost totals and the models it used, so the test
runs list, its usage sorts and the run metrics stop rolling them up from every span.

Revision ID: 77c1daaba46d
Revises: 84de22e9850a
Create Date: 2026-11-30
"""

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes
from rhesis.backend.app.models.guid import GUID

revision: str = "77c1daaba46d"
down_revision: Union[str, None] = "84de22e9850a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

_TABLE = "trace_usage"
_BACKFILL_CHUNK = 500

# Bodies from f4a91c3e7b52 (tenant_isolation) and b8d2f3e4a5c6 (project_isolation).
_TENANT_ISOLATION = f"""
    CREATE POLICY tenant_isolation ON {_TABLE} AS PERMISSIVE FOR ALL TO public
        USING (organization_id = (SELECT NULLIF(
            current_setting('app.current_organization', true), '')::uuid))
"""
_PROJECT_ISOLATION = f"""
    CREATE POLICY project_isolation ON {_TABLE}
        AS RESTRICTIVE
        FOR ALL
        USING (
            project_id = (SELECT NULLIF(current_setting('app.current_project', true), '')::uuid)
            OR project_id IS NULL
            OR (SELECT current_setting('app.current_organization', true)) = ''
        )
"""

_PROJECT_TRACE_IDS = sa.text(
    "SELECT DISTINCT trace_id FROM trace WHERE organization_id = CAST(:org_id AS uuid) "
    "AND project_id = CAST(:project_id AS uuid) AND deleted_at IS NULL"
)


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column(
            "id",
            GUID(),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("nano_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("organization_id", GUID(), nullable=False),
        sa.Column(
            "project_id",
            GUID(),
            sa.ForeignKey("project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("trace_id", sa.String(length=32), nullable=False),
        sa.Column(
            "test_run_id",
            GUID(),
            sa.ForeignKey("test_run.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("input_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("total_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("input_cost_usd", sa.Float(), server_default="0", nullable=False),
        sa.Column("output_cost_usd", sa.Float(), server_default="0", nullable=False),
        sa.Column("total_cost_usd", sa.Float(), nullable=True),
        sa.Column(
            "models", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.UniqueConstraint("organization_id", "trace_id", name="uq_trace_usage_org_trace"),
        sa.UniqueConstraint("nano_id", name="uq_trace_usage_nano_id"),
    )
    for column in ("id", "deleted_at", "organization_id", "project_id", "test_run_id"):
        op.create_index(f"ix_{_TABLE}_{column}", _TABLE, [column])

    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(_TENANT_ISOLATION)
    op.execute(_PROJECT_ISOLATION)

    _backfill()


def _backfill() -> None:
    """Write a row for every stored trace, one project at a time, then check coverage.

    A trace whose spans break the rollup is skipped rather than failing the upgrade
    (``refresh_trace_usage_isolated``). Each project is then checked for traces still
    without a row; those are retried one by one, and any that fail again are logged.
    Their usage reads as zero until their next span is written.

    Skipped when there are no spans, so a fresh install replaying this revision never
    runs app code against a schema that later revisions may have moved on from.
    """
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM trace)")).scalar():
        return

    from sqlalchemy.orm import Session

    from rhesis.backend.app.crud.trace_usage import (
        refresh_trace_usage_isolated,
        traces_without_usage,
    )

    session = Session(bind=conn)
    written = 0
    unrefreshed: list[str] = []
    for org_id, project_id in iter_tenant_scopes(conn):
        if project_id is None:
            continue  # trace.project_id is NOT NULL
        trace_ids = [
            row[0]
            for row in conn.execute(
                _PROJECT_TRACE_IDS, {"org_id": org_id, "project_id": project_id}
            )
        ]
        for start in range(0, len(trace_ids), _BACKFILL_CHUNK):
            refresh_trace_usage_isolated(
                session, org_id, trace_ids[start : start + _BACKFILL_CHUNK]
            )
        session.flush()

        missing = traces_without_usage(session, org_id, project_id)
        if missing:
            for trace_id in missing:
                refresh_trace_usage_isolated(session, org_id, [trace_id])
            session.flush()
            unrefreshed += traces_without_usage(session, org_id, project_id)
        written += len(trace_ids)

    logger.info("trace_usage backfill: %d trace(s), %d without a row", written, len(unrefreshed))
    if unrefreshed:
        logger.warning(
            "trace_usage backfill could not roll up %d trace(s): %s",
            len(unrefreshed),
            ", ".join(unrefreshed[:50]),
        )


def downgrade() -> None:
    op.drop_table(_TABLE)
