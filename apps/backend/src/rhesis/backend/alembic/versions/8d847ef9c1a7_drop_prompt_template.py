"""Drop the prompt_template table

Nothing reads prompt templates but their own routes. The table goes with the comments,
tasks and tags on them and the ``prompt_template:*`` capabilities.

Downgrade brings the table back empty.

Revision ID: 8d847ef9c1a7
Revises: c017dee8a566
Create Date: 2026-12-08
"""

import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes
from rhesis.backend.app.models.guid import GUID

revision: str = "8d847ef9c1a7"
down_revision: Union[str, None] = "c017dee8a566"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IN_SCOPE = """
    {t}.organization_id = CAST(:org_id AS uuid)
    AND {t}.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""
_ENTITY = "'PromptTemplate'"
_CLEANUP = (
    # Unlink before the comments go; the tasks are kept.
    f"UPDATE task k SET entity_type = NULL, entity_id = NULL WHERE k.entity_type = 'Comment'"
    f" AND k.entity_id IN (SELECT c.id FROM comment c WHERE c.entity_type = {_ENTITY})"
    f" AND {_IN_SCOPE.format(t='k')}",
    f"DELETE FROM comment c WHERE c.entity_type = {_ENTITY} AND {_IN_SCOPE.format(t='c')}",
    f"DELETE FROM tagged_item i WHERE i.entity_type = {_ENTITY} AND {_IN_SCOPE.format(t='i')}",
    f"UPDATE task k SET entity_type = NULL, entity_id = NULL"
    f" WHERE k.entity_type = {_ENTITY} AND {_IN_SCOPE.format(t='k')}",
)

_PROCEDURE = "delete_user_and_organization_data(text)"
_PROCEDURE_DELETE = re.compile(
    r"\n[ \t]*DELETE FROM prompt_template WHERE organization_id = ANY\(org_ids\);"
)
_RETIRED_CAPABILITIES = "name LIKE 'prompt_template:%'"


def _drop_procedure_delete() -> None:
    """The org deletion procedure deletes from the table; a hand-edited body is left alone."""
    conn = op.get_bind()
    oid = conn.execute(sa.text(f"SELECT to_regprocedure('{_PROCEDURE}')::oid")).scalar()
    if oid is None:
        return
    body = conn.execute(sa.text("SELECT pg_get_functiondef(:oid)"), {"oid": oid}).scalar()
    trimmed = _PROCEDURE_DELETE.sub("", body)
    if trimmed != body:
        conn.execute(sa.text(trimmed))


def upgrade() -> None:
    op.execute(f"UPDATE permission SET is_retired = true WHERE {_RETIRED_CAPABILITIES}")
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        for statement in _CLEANUP:
            conn.execute(sa.text(statement), {"org_id": org_id, "project_id": project_id})
    _drop_procedure_delete()
    op.drop_table("prompt_template")


def downgrade() -> None:
    op.execute(f"UPDATE permission SET is_retired = false WHERE {_RETIRED_CAPABILITIES}")
    op.create_table(
        "prompt_template",
        sa.Column("id", GUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("nano_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("organization_id", GUID(), sa.ForeignKey("organization.id"), nullable=True),
        sa.Column("project_id", GUID(), sa.ForeignKey("project.id"), nullable=True),
        sa.Column("user_id", GUID(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("topic_id", GUID(), sa.ForeignKey("topic.id"), nullable=True),
        sa.Column("parent_id", GUID(), sa.ForeignKey("prompt_template.id"), nullable=True),
        sa.Column("language_code", sa.String(), nullable=True),
        sa.Column("is_summary", sa.Boolean(), nullable=True),
        sa.Column("source_id", GUID(), sa.ForeignKey("source.id"), nullable=True),
        sa.Column("status_id", GUID(), sa.ForeignKey("status.id"), nullable=True),
        sa.UniqueConstraint("nano_id", name="uq_prompt_template_nano_id"),
    )
    # The names older migrations drop on their own downgrade.
    op.create_index("ix_prompt_template_id", "prompt_template", ["id"], unique=True)
    for column in ("organization_id", "project_id", "deleted_at"):
        op.create_index(f"ix_prompt_template_{column}", "prompt_template", [column])
    op.execute("ALTER TABLE prompt_template ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE prompt_template FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant_isolation ON prompt_template AS PERMISSIVE FOR ALL TO public
            USING (organization_id = (SELECT NULLIF(
                current_setting('app.current_organization', true), '')::uuid))
    """)
    op.execute("""
        CREATE POLICY project_isolation ON prompt_template AS RESTRICTIVE FOR ALL
            USING (
                project_id = (SELECT NULLIF(current_setting('app.current_project', true), '')::uuid)
                OR project_id IS NULL
                OR (SELECT current_setting('app.current_organization', true)) = ''
            )
    """)
