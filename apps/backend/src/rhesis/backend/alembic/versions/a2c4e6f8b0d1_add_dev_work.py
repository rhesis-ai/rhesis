"""Add dev work: dev_work and dev_work_item

A dev_work row groups a coding agent's work on one checkout and git branch: Rhesis opens
and joins it on its own. Items record what it created or used, so discard can delete
them. Also seeds ``dev_work:update``, which discard checks. Built-in roles compute their
sets from code, so no ``role_permission`` rows.

Revision ID: a2c4e6f8b0d1
Revises: f8b1d3a5c7e9
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "a2c4e6f8b0d1"
down_revision: Union[str, None] = "f8b1d3a5c7e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_WORK = "dev_work"
_ITEM = "dev_work_item"
_TABLES = (_WORK, _ITEM)

_PERMISSIONS: list[tuple[str, str, str]] = [
    ("dev_work:update", "Discard a branch's work", "update"),
]


def _table_exists(name: str) -> bool:
    return name in inspect(op.get_bind()).get_table_names()


def _base_columns() -> list[sa.Column]:
    return [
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
    ]


def _work_fk() -> sa.Column:
    return sa.Column(
        "dev_work_id",
        UUID(),
        sa.ForeignKey("dev_work.id", ondelete="CASCADE"),
        nullable=False,
    )


def _create_base_indexes(table: str) -> None:
    op.create_index(f"ix_{table}_id", table, ["id"], unique=True)
    op.create_index(f"ix_{table}_deleted_at", table, ["deleted_at"])
    op.create_index(f"ix_{table}_organization_id", table, ["organization_id"])
    op.create_index(f"ix_{table}_project_id", table, ["project_id"])


def _create_work() -> None:
    op.create_table(
        _WORK,
        *_base_columns(),
        sa.Column("user_id", UUID(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("repo", JSONB(), nullable=False),
        sa.Column("branch", sa.String(200), nullable=False),
        sa.CheckConstraint("status IN ('active','discarded')", name="ck_dev_work_status"),
    )
    _create_base_indexes(_WORK)
    op.create_index("ix_dev_work_user_id", _WORK, ["user_id"])
    op.create_index("ix_dev_work_project_user_status", _WORK, ["project_id", "user_id", "status"])
    # One active group per user, project, checkout and branch, even when first writes race.
    op.execute("""
        CREATE UNIQUE INDEX uq_dev_work_active_group ON dev_work
            (user_id, project_id, branch, coalesce(repo->>'checkout_id', ''))
            WHERE status = 'active' AND deleted_at IS NULL
    """)


def _create_item() -> None:
    op.create_table(
        _ITEM,
        *_base_columns(),
        _work_fk(),
        sa.Column("entity_type", sa.String(64), nullable=False),
        sa.Column("entity_id", UUID(), nullable=False),
        sa.Column("role", sa.String(8), nullable=False),
        sa.UniqueConstraint(
            "dev_work_id", "entity_type", "entity_id", name="uq_dev_work_item_entity"
        ),
        sa.CheckConstraint("role IN ('created','used')", name="ck_dev_work_item_role"),
    )
    _create_base_indexes(_ITEM)


def _enable_rls(table: str) -> None:
    # Current policy bodies: tenant_isolation from f4a91c3e7b52, project_isolation
    # from b8d2f3e4a5c6.
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    op.execute(f"""
        CREATE POLICY tenant_isolation ON {table} AS PERMISSIVE FOR ALL TO public
            USING (organization_id = (SELECT NULLIF(
                current_setting('app.current_organization', true), '')::uuid))
    """)
    op.execute(f"DROP POLICY IF EXISTS project_isolation ON {table}")
    op.execute(f"""
        CREATE POLICY project_isolation ON {table}
            AS RESTRICTIVE
            FOR ALL
            USING (
                project_id = (SELECT NULLIF(current_setting('app.current_project', true), '')::uuid)
                OR project_id IS NULL
                OR (SELECT current_setting('app.current_organization', true)) = ''
            )
    """)


def _seed_permissions() -> None:
    op.get_bind().execute(
        sa.text(
            """
            INSERT INTO permission (
                id, name, display_name, resource_type, action, scope,
                is_retired, created_at, updated_at
            )
            VALUES (
                gen_random_uuid(), :name, :display_name, 'dev_work',
                :action, 'project', false, now(), now()
            )
            ON CONFLICT (name) DO NOTHING
            """
        ),
        [
            {"name": name, "display_name": display_name, "action": action}
            for name, display_name, action in _PERMISSIONS
        ],
    )


def upgrade() -> None:
    if not _table_exists(_WORK):
        _create_work()
    if not _table_exists(_ITEM):
        _create_item()
    # Outside the guards, so a table made some other way gets the policies too.
    for table in _TABLES:
        _enable_rls(table)
    _seed_permissions()


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM permission WHERE name = ANY(:names)"),
        {"names": [name for name, *_ in _PERMISSIONS]},
    )
    for table in reversed(_TABLES):
        if _table_exists(table):
            op.execute(f"DROP POLICY IF EXISTS project_isolation ON {table}")
            op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
            op.drop_table(table)
