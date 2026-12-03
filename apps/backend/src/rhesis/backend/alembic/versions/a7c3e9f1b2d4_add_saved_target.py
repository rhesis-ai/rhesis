"""Add the saved_target table and metric.saved_target_id

A saved target is a named metric target in a project; metrics reference it by id.

Revision ID: a7c3e9f1b2d4
Revises: c3d9e1f7a2b4
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "a7c3e9f1b2d4"
down_revision: Union[str, None] = "c3d9e1f7a2b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "saved_target"
_INDEXES = [
    ("ix_saved_target_id", ["id"], True),
    ("ix_saved_target_deleted_at", ["deleted_at"], False),
    ("ix_saved_target_organization_id", ["organization_id"], False),
    ("ix_saved_target_project_id", ["project_id"], False),
]


def _table_exists(name: str) -> bool:
    return name in inspect(op.get_bind()).get_table_names()


def _column_exists(table: str, column: str) -> bool:
    return column in [c["name"] for c in inspect(op.get_bind()).get_columns(table)]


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
    if not _table_exists(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("id", UUID(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
            sa.Column("nano_id", sa.String(), nullable=True, unique=True),
            sa.Column(
                "created_at",
                sa.TIMESTAMP(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.TIMESTAMP(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
            sa.Column("organization_id", UUID(), sa.ForeignKey("organization.id"), nullable=True),
            sa.Column("project_id", UUID(), sa.ForeignKey("project.id"), nullable=True),
            sa.Column("user_id", UUID(), sa.ForeignKey("user.id"), nullable=True),
            sa.Column("updated_by_id", UUID(), sa.ForeignKey("user.id"), nullable=True),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("target", JSONB(), nullable=False),
        )
        for name, columns, unique in _INDEXES:
            op.create_index(name, _TABLE, columns, unique=unique)
        # A name is unique among a project's live targets; a deleted one frees its name.
        op.create_index(
            "uq_saved_target_project_name",
            _TABLE,
            ["project_id", "name"],
            unique=True,
            postgresql_where=sa.text("deleted_at IS NULL"),
        )

    # Outside the guard, so a table made some other way gets the policies too.
    _enable_rls()

    if not _column_exists("metric", "saved_target_id"):
        op.add_column(
            "metric",
            sa.Column(
                "saved_target_id",
                UUID(),
                sa.ForeignKey("saved_target.id", ondelete="RESTRICT"),
                nullable=True,
            ),
        )
        op.create_index("ix_metric_saved_target_id", "metric", ["saved_target_id"])


def downgrade() -> None:
    if _column_exists("metric", "saved_target_id"):
        op.drop_index("ix_metric_saved_target_id", table_name="metric")
        op.drop_column("metric", "saved_target_id")
    if _table_exists(_TABLE):
        op.execute(f"DROP POLICY IF EXISTS project_isolation ON {_TABLE}")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {_TABLE}")
        op.drop_index("uq_saved_target_project_name", table_name=_TABLE)
        for name, _, _ in reversed(_INDEXES):
            op.drop_index(name, table_name=_TABLE)
        op.drop_table(_TABLE)
