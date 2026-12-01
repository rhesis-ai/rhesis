"""Add the metric_result table: one row per metric result and per judged unit

Test results keep their results in ``test_result.test_metrics`` and production traces in
``trace.trace_metrics``. This table holds the same results as rows, one per metric (its
combined verdict) and one per unit a per-unit metric judged, so insights and the trace view
read plain columns. Plain btree indexes only: expression and GIN indexes aren't used under RLS.

The unique indexes make a replace idempotent and catch a double write. They key units by
their place in the judged order, not their span id: a tool call reported in a response has none. ``NULLS NOT DISTINCT``
needs Postgres 15; every deployment runs 16.

Revision ID: ca5d566349e8
Revises: 1924e6ab1c6f
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "ca5d566349e8"
down_revision: Union[str, None] = "1924e6ab1c6f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "metric_result"

# Bodies copied from f4a91c3e7b52 (tenant_isolation) and b8d2f3e4a5c6 (project_isolation).
_TENANT_ISOLATION = f"""
    CREATE POLICY tenant_isolation ON {TABLE} AS PERMISSIVE FOR ALL TO public
        USING (organization_id = (SELECT NULLIF(
            current_setting('app.current_organization', true), '')::uuid))
"""
_PROJECT_ISOLATION = f"""
    CREATE POLICY project_isolation ON {TABLE}
        AS RESTRICTIVE
        FOR ALL
        USING (
            project_id = (SELECT NULLIF(current_setting('app.current_project', true), '')::uuid)
            OR project_id IS NULL
            OR (SELECT current_setting('app.current_organization', true)) = ''
        )
"""

# (name, columns); a column string may carry DESC.
_INDEXES = [
    ("ix_metric_result_project_occurred", ["project_id", sa.text("occurred_at DESC")]),
    (
        "ix_metric_result_project_metric_occurred",
        ["project_id", "metric_name", sa.text("occurred_at DESC")],
    ),
    ("ix_metric_result_project_trace", ["project_id", "trace_id"]),
    ("ix_metric_result_test_result", ["test_result_id"]),
    ("ix_metric_result_test_run", ["test_run_id"]),
    ("ix_metric_result_span_row", ["span_row_id"]),
]

# A trace id is unique only within a project: the same trace stored in two projects (or
# orgs) keeps both sets of rows.
_UNIQUE = [
    (
        "uq_metric_result_test",
        "test",
        "organization_id, project_id, metric_name, test_result_id, unit_index",
    ),
    (
        "uq_metric_result_trace",
        "trace",
        "organization_id, project_id, metric_name, trace_id, subject_span_id, unit_index",
    ),
]


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", UUID(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "organization_id",
            UUID(),
            sa.ForeignKey("organization.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id", UUID(), sa.ForeignKey("project.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("level", sa.String(), nullable=False),
        sa.Column(
            "metric_id", UUID(), sa.ForeignKey("metric.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("metric_name", sa.Text(), nullable=False),
        sa.Column("target", sa.String(), nullable=True),
        sa.Column(
            "test_result_id",
            UUID(),
            sa.ForeignKey("test_result.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "test_run_id", UUID(), sa.ForeignKey("test_run.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column("trace_id", sa.String(32), nullable=True),
        sa.Column("subject_span_id", sa.String(16), nullable=True),
        sa.Column(
            "span_row_id", UUID(), sa.ForeignKey("trace.id", ondelete="CASCADE"), nullable=True
        ),
        sa.Column("unit_span_id", sa.String(16), nullable=True),
        sa.Column("unit_index", sa.SmallInteger(), nullable=True),
        sa.Column("span_kind", sa.String(), nullable=True),
        sa.Column("span_name", sa.Text(), nullable=True),
        sa.Column("agent_name", sa.Text(), nullable=True),
        sa.Column("is_successful", sa.Boolean(), nullable=True),
        sa.Column("not_applicable", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("score_label", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("measured", JSONB(), nullable=True),
        sa.Column("expected", JSONB(), nullable=True),
        sa.Column("automated_success", sa.Boolean(), nullable=True),
        sa.Column("has_override", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("environment", sa.String(), nullable=True),
        sa.Column("occurred_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.CheckConstraint("source IN ('test', 'trace')", name="ck_metric_result_source"),
        sa.CheckConstraint("level IN ('metric', 'unit')", name="ck_metric_result_level"),
    )
    for name, columns in _INDEXES:
        op.create_index(name, TABLE, columns)
    for name, source, columns in _UNIQUE:
        op.execute(
            f"CREATE UNIQUE INDEX {name} ON {TABLE} ({columns}) NULLS NOT DISTINCT "
            f"WHERE source = '{source}'"
        )

    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(_TENANT_ISOLATION)
    op.execute(_PROJECT_ISOLATION)


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS project_isolation ON {TABLE}")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {TABLE}")
    op.drop_table(TABLE)
