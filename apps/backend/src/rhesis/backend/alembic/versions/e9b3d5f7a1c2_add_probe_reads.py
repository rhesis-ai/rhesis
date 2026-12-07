"""Add probe reads

``probe_read`` holds the state each probe read before and after each test of a run, so a
run's effects can be shown and checked again later.

Revision ID: e9b3d5f7a1c2
Revises: d6f8a0c2e4b7
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "e9b3d5f7a1c2"
down_revision: Union[str, None] = "d6f8a0c2e4b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "probe_read"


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
            "test_run_id",
            UUID(),
            sa.ForeignKey("test_run.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "test_result_id",
            UUID(),
            sa.ForeignKey("test_result.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("test_id", UUID(), nullable=False),
        sa.Column("repeat_index", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("probe_name", sa.String(128), nullable=False),
        sa.Column("phase", sa.String(8), nullable=False),
        sa.Column("state", JSONB(), nullable=True),
        sa.Column("state_hash", sa.String(64), nullable=True),
        sa.Column("error", sa.String(1000), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.CheckConstraint("phase IN ('before','after')", name="ck_probe_read_phase"),
    )
    op.create_index(f"ix_{_TABLE}_id", _TABLE, ["id"], unique=True)
    op.create_index(f"ix_{_TABLE}_deleted_at", _TABLE, ["deleted_at"])
    op.create_index(f"ix_{_TABLE}_organization_id", _TABLE, ["organization_id"])
    op.create_index(f"ix_{_TABLE}_project_id", _TABLE, ["project_id"])
    op.create_index(
        "ix_probe_read_run_test_repeat", _TABLE, ["test_run_id", "test_id", "repeat_index"]
    )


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
