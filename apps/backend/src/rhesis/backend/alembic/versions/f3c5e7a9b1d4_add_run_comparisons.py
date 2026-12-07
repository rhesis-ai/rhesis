"""Add run comparisons

``run_comparison`` keeps each ``compare_runs`` result: a run, its baseline, the verdict and
the whole output, so a session can show what was compared and how.

Revision ID: f3c5e7a9b1d4
Revises: e9b3d5f7a1c2
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "f3c5e7a9b1d4"
down_revision: Union[str, None] = "e9b3d5f7a1c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "run_comparison"


def _create_table() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", UUID(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("nano_id", sa.String(), nullable=True, unique=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("organization_id", UUID(), sa.ForeignKey("organization.id"), nullable=True),
        sa.Column("project_id", UUID(), sa.ForeignKey("project.id"), nullable=True),
        sa.Column(
            "test_run_id", UUID(), sa.ForeignKey("test_run.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "baseline_run_id",
            UUID(),
            sa.ForeignKey("test_run.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("baseline_kind", sa.String(16), nullable=False),
        sa.Column(
            "dev_session_id",
            UUID(),
            sa.ForeignKey("dev_session.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("verdict", sa.String(24), nullable=False),
        sa.Column("method", sa.String(32), nullable=False),
        sa.Column("result", JSONB(), nullable=False),
        sa.CheckConstraint(
            "baseline_kind IN ('merged','previous','explicit')",
            name="ck_run_comparison_baseline_kind",
        ),
        sa.CheckConstraint(
            "verdict IN ('better','worse','not_distinguishable','too_few_tests')",
            name="ck_run_comparison_verdict",
        ),
    )
    op.create_index(f"ix_{_TABLE}_id", _TABLE, ["id"], unique=True)
    op.create_index(f"ix_{_TABLE}_deleted_at", _TABLE, ["deleted_at"])
    op.create_index(f"ix_{_TABLE}_organization_id", _TABLE, ["organization_id"])
    op.create_index(f"ix_{_TABLE}_project_id", _TABLE, ["project_id"])
    op.create_index(f"ix_{_TABLE}_test_run_id", _TABLE, ["test_run_id"])
    op.create_index(f"ix_{_TABLE}_dev_session_id", _TABLE, ["dev_session_id"])


def _enable_rls() -> None:
    # Current policy bodies: tenant_isolation from f4a91c3e7b52, project_isolation
    # from b8d2f3e4a5c6.
    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {_TABLE}")
    op.execute(f"""
        CREATE POLICY tenant_isolation ON {_TABLE} AS PERMISSIVE FOR ALL TO public
            USING (organization_id = (SELECT NULLIF(
                current_setting('app.current_organization', true), '')::uuid))
    """)
    op.execute(f"DROP POLICY IF EXISTS project_isolation ON {_TABLE}")
    op.execute(f"""
        CREATE POLICY project_isolation ON {_TABLE}
            AS RESTRICTIVE
            FOR ALL
            USING (
                project_id = (SELECT NULLIF(current_setting('app.current_project', true), '')::uuid)
                OR project_id IS NULL
                OR (SELECT current_setting('app.current_organization', true)) = ''
            )
    """)


def upgrade() -> None:
    if _TABLE not in inspect(op.get_bind()).get_table_names():
        _create_table()
    # Outside the guard, so a table made some other way gets the policies too.
    _enable_rls()


def downgrade() -> None:
    if _TABLE in inspect(op.get_bind()).get_table_names():
        op.execute(f"DROP POLICY IF EXISTS project_isolation ON {_TABLE}")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {_TABLE}")
        op.drop_table(_TABLE)
