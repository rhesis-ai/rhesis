"""Add code versions, agent surfaces, run origin and repeats

``code_version`` and ``agent_surface`` store, once per fingerprint per project, the code
a run ran on and what its models were sent. ``test_run`` gains where it was started
(``origin``), links to both, and its dev session. ``test_result`` gains ``repeat_index``
so one run can hold several repeats of a test.

Revision ID: d6f8a0c2e4b7
Revises: c5e7a9b1d3f2
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "d6f8a0c2e4b7"
down_revision: Union[str, None] = "c5e7a9b1d3f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CODE = "code_version"
_SURFACE = "agent_surface"
_TABLES = (_CODE, _SURFACE)


def _inspector():
    return inspect(op.get_bind())


def _table_exists(name: str) -> bool:
    return name in _inspector().get_table_names()


def _column_exists(table: str, column: str) -> bool:
    return column in {c["name"] for c in _inspector().get_columns(table)}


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


def _create_base_indexes(table: str) -> None:
    op.create_index(f"ix_{table}_id", table, ["id"], unique=True)
    op.create_index(f"ix_{table}_deleted_at", table, ["deleted_at"])
    op.create_index(f"ix_{table}_organization_id", table, ["organization_id"])
    op.create_index(f"ix_{table}_project_id", table, ["project_id"])


def _create_fingerprint_index(table: str) -> None:
    op.create_index(
        f"uq_{table}_project_fingerprint",
        table,
        ["project_id", "fingerprint"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def _create_code_version() -> None:
    op.create_table(
        _CODE,
        *_base_columns(),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("git_sha", sa.String(40), nullable=True),
        sa.Column("branch", sa.String(255), nullable=True),
        sa.Column("remote_key", sa.String(512), nullable=True),
        sa.Column("dirty", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("dirty_files", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("on_main", sa.Boolean(), nullable=True),
        sa.Column("attributes", JSONB(), nullable=True),
    )
    _create_base_indexes(_CODE)
    _create_fingerprint_index(_CODE)


def _create_agent_surface() -> None:
    op.create_table(
        _SURFACE,
        *_base_columns(),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("prompt_hash", sa.String(64), nullable=False),
        sa.Column("tools_hash", sa.String(64), nullable=False),
        sa.Column("model_hash", sa.String(64), nullable=False),
        sa.Column("content", JSONB(), nullable=False),
    )
    _create_base_indexes(_SURFACE)
    _create_fingerprint_index(_SURFACE)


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


def _add_run_columns() -> None:
    if not _column_exists("test_run", "origin"):
        op.add_column(
            "test_run",
            sa.Column("origin", sa.String(16), nullable=False, server_default="platform"),
        )
        op.create_check_constraint(
            "ck_test_run_origin", "test_run", "origin IN ('local','ci','platform')"
        )
        op.create_index(
            "ix_test_run_project_origin_created", "test_run", ["project_id", "origin", "created_at"]
        )
    links = (
        ("code_version_id", _CODE, True),
        ("surface_id", _SURFACE, False),
        ("dev_session_id", "dev_session", True),
    )
    for column, target, indexed in links:
        if _column_exists("test_run", column):
            continue
        op.add_column("test_run", sa.Column(column, UUID(), nullable=True))
        op.create_foreign_key(
            f"fk_test_run_{column}", "test_run", target, [column], ["id"], ondelete="SET NULL"
        )
        if indexed:
            op.create_index(f"ix_test_run_{column}", "test_run", [column])


def _add_repeat_index() -> None:
    if _column_exists("test_result", "repeat_index"):
        return
    op.add_column(
        "test_result",
        sa.Column("repeat_index", sa.SmallInteger(), nullable=False, server_default="0"),
    )
    op.create_index(
        "ix_test_result_run_test_repeat", "test_result", ["test_run_id", "test_id", "repeat_index"]
    )


def upgrade() -> None:
    if not _table_exists(_CODE):
        _create_code_version()
    if not _table_exists(_SURFACE):
        _create_agent_surface()
    # Outside the guards, so a table made some other way gets the policies too.
    for table in _TABLES:
        _enable_rls(table)
    _add_run_columns()
    _add_repeat_index()


def downgrade() -> None:
    if _column_exists("test_result", "repeat_index"):
        op.drop_index("ix_test_result_run_test_repeat", table_name="test_result")
        op.drop_column("test_result", "repeat_index")
    for column in ("dev_session_id", "surface_id", "code_version_id"):
        if _column_exists("test_run", column):
            op.drop_constraint(f"fk_test_run_{column}", "test_run", type_="foreignkey")
            op.drop_column("test_run", column)
    if _column_exists("test_run", "origin"):
        op.drop_index("ix_test_run_project_origin_created", table_name="test_run")
        op.drop_constraint("ck_test_run_origin", "test_run", type_="check")
        op.drop_column("test_run", "origin")
    for table in reversed(_TABLES):
        if _table_exists(table):
            op.execute(f"DROP POLICY IF EXISTS project_isolation ON {table}")
            op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
            op.drop_table(table)
