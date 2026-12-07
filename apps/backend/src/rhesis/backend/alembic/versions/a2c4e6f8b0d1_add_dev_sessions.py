"""Add dev sessions: dev_session, dev_session_item and dev_session_event

A dev session is one piece of work a coding agent does for one request. Items record
what it created or used; events are its timeline. Also seeds the six ``dev_session:*``
permissions. Built-in roles compute their sets from code, so no ``role_permission`` rows.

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

_SESSION = "dev_session"
_ITEM = "dev_session_item"
_EVENT = "dev_session_event"
_TABLES = (_SESSION, _ITEM, _EVENT)

_PERMISSIONS: list[tuple[str, str, str]] = [
    ("dev_session:read", "Read dev sessions", "read"),
    ("dev_session:create", "Start dev session", "create"),
    ("dev_session:update", "Update dev session", "update"),
    ("dev_session:delete", "Delete dev session", "delete"),
    ("dev_session:update:own", "Update own dev session", "update:own"),
    ("dev_session:delete:own", "Delete own dev session", "delete:own"),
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


def _session_fk() -> sa.Column:
    return sa.Column(
        "dev_session_id",
        UUID(),
        sa.ForeignKey("dev_session.id", ondelete="CASCADE"),
        nullable=False,
    )


def _create_base_indexes(table: str) -> None:
    op.create_index(f"ix_{table}_id", table, ["id"], unique=True)
    op.create_index(f"ix_{table}_deleted_at", table, ["deleted_at"])
    op.create_index(f"ix_{table}_organization_id", table, ["organization_id"])
    op.create_index(f"ix_{table}_project_id", table, ["project_id"])


def _create_session() -> None:
    op.create_table(
        _SESSION,
        *_base_columns(),
        sa.Column("user_id", UUID(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("request", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("repo", JSONB(), nullable=False),
        sa.Column("approval_mode", sa.String(16), nullable=False, server_default="plan"),
        sa.Column("budget_usd", sa.Numeric(10, 4), nullable=True),
        sa.Column("plan", JSONB(), nullable=True),
        sa.Column("ended_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('active','kept','discarded')", name="ck_dev_session_status"),
        sa.CheckConstraint(
            "approval_mode IN ('plan','each_create','each_run')",
            name="ck_dev_session_approval_mode",
        ),
    )
    _create_base_indexes(_SESSION)
    op.create_index("ix_dev_session_user_id", _SESSION, ["user_id"])
    op.create_index("ix_dev_session_project_created", _SESSION, ["project_id", "created_at"])


def _create_item() -> None:
    op.create_table(
        _ITEM,
        *_base_columns(),
        _session_fk(),
        sa.Column("entity_type", sa.String(64), nullable=False),
        sa.Column("entity_id", UUID(), nullable=False),
        sa.Column("role", sa.String(8), nullable=False),
        sa.UniqueConstraint(
            "dev_session_id", "entity_type", "entity_id", name="uq_dev_session_item_entity"
        ),
        sa.CheckConstraint("role IN ('created','used')", name="ck_dev_session_item_role"),
    )
    _create_base_indexes(_ITEM)


def _create_event() -> None:
    op.create_table(
        _EVENT,
        *_base_columns(),
        _session_fk(),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("data", JSONB(), nullable=False),
        sa.Column("entity_type", sa.String(64), nullable=True),
        sa.Column("entity_id", UUID(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('read','plan','approval','run','comparison','change','note','budget_stop')",
            name="ck_dev_session_event_kind",
        ),
    )
    _create_base_indexes(_EVENT)
    op.create_index(
        "ix_dev_session_event_session_created", _EVENT, ["dev_session_id", "created_at"]
    )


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
                gen_random_uuid(), :name, :display_name, 'dev_session',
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
    if not _table_exists(_SESSION):
        _create_session()
    if not _table_exists(_ITEM):
        _create_item()
    if not _table_exists(_EVENT):
        _create_event()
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
