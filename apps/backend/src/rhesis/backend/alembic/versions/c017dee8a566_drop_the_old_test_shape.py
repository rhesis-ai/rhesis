"""Drop the old test shape: prompts, categories and test types

Tests are turns, a simulation, expectations and metrics; nothing reads ``test.prompt_id``,
``test.test_type_id``, ``test.test_configuration`` or ``test_result.prompt_id`` any more.
The ``prompt``, ``prompt_test_set`` and ``category`` tables go with them, and so do the
``TestType`` and ``TestSetType`` lookup rows, the comments and tags on prompts and
categories and the ``prompt:*`` and ``category:*`` capabilities. A metric tuning case's
payload, which its prompt held, moves to the case's ``test_parameters``.

Downgrade brings the columns and tables back empty.

Revision ID: c017dee8a566
Revises: b7e2c4d9a1f3
Create Date: 2026-12-08
"""

import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes
from rhesis.backend.app.models.guid import GUID

revision: str = "c017dee8a566"
down_revision: Union[str, None] = "b7e2c4d9a1f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IN_SCOPE = """
    {t}.organization_id = CAST(:org_id AS uuid)
    AND {t}.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""

# Row-level security hides a prompt in another project, so every scope's are gathered first.
_PROMPTS = "CREATE TEMP TABLE _old_prompt (id uuid, content text, expected_response text)"
_GATHER = f"""
INSERT INTO _old_prompt SELECT p.id, p.content, p.expected_response FROM prompt p
WHERE {_IN_SCOPE.format(t="p")}
"""

# A payload that isn't a JSON object is a case from before the payload existed: its input.
_TUNING_PAYLOADS = f"""
UPDATE test t SET test_parameters = CASE
    WHEN pg_input_is_valid(p.content, 'jsonb') THEN CASE
        WHEN jsonb_typeof(p.content::jsonb) = 'object' THEN p.content::jsonb
        ELSE jsonb_build_object('input', p.content) END
    ELSE jsonb_build_object('input', p.content) END
FROM _old_prompt p
WHERE p.id = t.prompt_id AND t.metric_id IS NOT NULL AND {_IN_SCOPE.format(t="t")}
"""

_FIRST_TURN = """jsonb_build_array(jsonb_build_object(
    'input', btrim(p.content),
    'expect', jsonb_strip_nulls(jsonb_build_object('response', p.expected_response))))"""

# A scripted test the turns migration couldn't reach keeps its text.
_STRANDED_TESTS = f"""
UPDATE test t SET turns = {_FIRST_TURN}
FROM _old_prompt p
WHERE p.id = t.prompt_id AND t.metric_id IS NULL AND NOT t.simulate
    AND t.turns = '[]'::jsonb AND btrim(p.content) <> '' AND {_IN_SCOPE.format(t="t")}
"""

# A result whose test was gone before results stored the test as it ran keeps what it sent.
_STRANDED_RESULTS = f"""
UPDATE test_result r SET test_spec = jsonb_build_object(
    'turns', {_FIRST_TURN}, 'expect', '{{}}'::jsonb, 'metrics', '[]'::jsonb)
FROM _old_prompt p
WHERE p.id = r.prompt_id AND r.test_spec IS NULL AND btrim(p.content) <> ''
    AND {_IN_SCOPE.format(t="r")}
"""

_OLD_ENTITIES = "('Prompt', 'Category')"
_CLEANUP = (
    # Tasks on those comments stay too.
    f"UPDATE task k SET entity_type = NULL, entity_id = NULL WHERE k.entity_type = 'Comment'"
    f" AND k.entity_id IN (SELECT c.id FROM comment c WHERE c.entity_type IN {_OLD_ENTITIES})"
    f" AND {_IN_SCOPE.format(t='k')}",
    f"DELETE FROM comment c WHERE c.entity_type IN {_OLD_ENTITIES} AND {_IN_SCOPE.format(t='c')}",
    f"DELETE FROM tagged_item i WHERE i.entity_type IN {_OLD_ENTITIES}"
    f" AND {_IN_SCOPE.format(t='i')}",
    # A task stays; it just no longer points at a prompt or category.
    f"UPDATE task k SET entity_type = NULL, entity_id = NULL"
    f" WHERE k.entity_type IN {_OLD_ENTITIES} AND {_IN_SCOPE.format(t='k')}",
)
_LOOKUPS = f"""
DELETE FROM type_lookup l WHERE l.type_name IN ('TestType', 'TestSetType')
    AND {_IN_SCOPE.format(t="l")}
"""

_VIEWS = {
    "v_test_stats": ("test_type_id", "prompt_id"),
    "v_test_result_stats": ("prompt_id", "test_type_id"),
}
# Where each column goes back on downgrade: after the column named.
_DOWN_AFTER = {
    "v_test_stats": (("topic_id", "test_type_id"), ("owner_id", "prompt_id")),
    "v_test_result_stats": (("owner_id", "prompt_id"), ("prompt_id", "test_type_id")),
}

_PROCEDURE = "delete_user_and_organization_data(text)"
_PROCEDURE_DELETES = re.compile(
    r"\n[ \t]*DELETE FROM (?:prompt|category) WHERE organization_id = ANY\(org_ids\);"
)


def _each_scope(*statements: str) -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        for statement in statements:
            conn.execute(sa.text(statement), {"org_id": org_id, "project_id": project_id})


def _rewrite_view(view: str, changes: Sequence[tuple[str, str]]) -> None:
    """Recreate the view from its live definition with each change applied once, keeping
    its grants."""
    conn = op.get_bind()
    definition = conn.execute(sa.text(f"SELECT pg_get_viewdef('{view}'::regclass, true)")).scalar()
    for pattern, replacement in changes:
        definition, changed = re.subn(pattern, replacement, definition, count=1, flags=re.M)
        if changed != 1:
            raise RuntimeError(f"{view}: no match for {pattern!r}")
    grantees = conn.execute(
        sa.text(
            "SELECT DISTINCT grantee FROM information_schema.role_table_grants"
            " WHERE table_schema = 'public' AND table_name = :view"
            " AND privilege_type = 'SELECT' AND grantee <> CURRENT_USER"
        ),
        {"view": view},
    ).scalars()
    targets = ["PUBLIC" if g == "PUBLIC" else f'"{g}"' for g in grantees]
    op.execute(f"DROP VIEW {view}")
    op.execute(f"CREATE VIEW {view} WITH (security_invoker = true) AS {definition}")
    for target in targets:
        op.execute(f"GRANT SELECT ON {view} TO {target}")


def _drop_procedure_deletes() -> None:
    """The org deletion procedure deletes from the dropped tables; a hand-edited body is left
    alone."""
    conn = op.get_bind()
    oid = conn.execute(sa.text(f"SELECT to_regprocedure('{_PROCEDURE}')::oid")).scalar()
    if oid is None:
        return
    body = conn.execute(sa.text("SELECT pg_get_functiondef(:oid)"), {"oid": oid}).scalar()
    trimmed = _PROCEDURE_DELETES.sub("", body)
    if trimmed != body:
        conn.execute(sa.text(trimmed))


_RETIRED_CAPABILITIES = "name LIKE 'prompt:%' OR name LIKE 'category:%'"


def upgrade() -> None:
    op.execute(f"UPDATE permission SET is_retired = true WHERE {_RETIRED_CAPABILITIES}")
    op.execute(_PROMPTS)
    _each_scope(_GATHER)
    _each_scope(_TUNING_PAYLOADS, _STRANDED_TESTS, _STRANDED_RESULTS, *_CLEANUP)
    op.execute("DROP TABLE _old_prompt")
    for view, columns in _VIEWS.items():
        _rewrite_view(view, [(rf"^\s*t\.{column},\n", "") for column in columns])
    _drop_procedure_deletes()
    op.drop_column("test", "prompt_id")
    op.drop_column("test", "test_type_id")
    op.drop_column("test", "test_configuration")
    op.drop_column("test_result", "prompt_id")
    op.drop_column("prompt_template", "category_id")
    _each_scope(_LOOKUPS)
    op.drop_table("prompt_test_set")
    op.drop_table("prompt")
    op.drop_table("category")


def _tenant_columns() -> list:
    return [
        sa.Column("id", GUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("nano_id", sa.String(), nullable=True, unique=True),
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
    ]


def _isolate(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"""
        CREATE POLICY tenant_isolation ON {table} AS PERMISSIVE FOR ALL TO public
            USING (organization_id = (SELECT NULLIF(
                current_setting('app.current_organization', true), '')::uuid))
    """)
    op.execute(f"""
        CREATE POLICY project_isolation ON {table} AS RESTRICTIVE FOR ALL
            USING (
                project_id = (SELECT NULLIF(current_setting('app.current_project', true), '')::uuid)
                OR project_id IS NULL
                OR (SELECT current_setting('app.current_organization', true)) = ''
            )
    """)


def downgrade() -> None:
    op.execute(f"UPDATE permission SET is_retired = false WHERE {_RETIRED_CAPABILITIES}")
    op.create_table(
        "category",
        *_tenant_columns(),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("entity_type_id", GUID(), sa.ForeignKey("type_lookup.id"), nullable=True),
        sa.Column("status_id", GUID(), sa.ForeignKey("status.id"), nullable=True),
    )
    op.create_index("ix_category_org_created", "category", ["organization_id", "created_at"])
    op.create_table(
        "prompt",
        *_tenant_columns(),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("category_id", GUID(), sa.ForeignKey("category.id"), nullable=True),
        sa.Column("attack_category_id", GUID(), sa.ForeignKey("category.id"), nullable=True),
        sa.Column("topic_id", GUID(), sa.ForeignKey("topic.id"), nullable=True),
        sa.Column("language_code", sa.String(), nullable=False, server_default="en-US"),
        sa.Column("requirement_id", GUID(), sa.ForeignKey("requirement.id"), nullable=True),
        sa.Column("parent_id", GUID(), sa.ForeignKey("prompt.id"), nullable=True),
        sa.Column("prompt_template_id", GUID(), sa.ForeignKey("prompt_template.id"), nullable=True),
        sa.Column("expected_response", sa.Text(), nullable=True),
        sa.Column("source_id", GUID(), sa.ForeignKey("source.id"), nullable=True),
        sa.Column("status_id", GUID(), sa.ForeignKey("status.id"), nullable=True),
    )
    op.create_index("ix_prompt_org_created", "prompt", ["organization_id", "created_at"])
    op.create_table(
        "prompt_test_set",
        sa.Column("prompt_id", GUID(), sa.ForeignKey("prompt.id"), nullable=True),
        sa.Column("test_set_id", GUID(), sa.ForeignKey("test_set.id"), nullable=True),
        sa.Column("user_id", GUID(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("organization_id", GUID(), sa.ForeignKey("organization.id"), nullable=True),
    )
    for table in ("category", "prompt"):
        _isolate(table)
    op.add_column(
        "prompt_template",
        sa.Column("category_id", GUID(), sa.ForeignKey("category.id"), nullable=True),
    )
    op.add_column(
        "test_result", sa.Column("prompt_id", GUID(), sa.ForeignKey("prompt.id"), nullable=True)
    )
    op.add_column("test", sa.Column("test_configuration", postgresql.JSONB(), nullable=True))
    op.add_column(
        "test",
        sa.Column("test_type_id", GUID(), sa.ForeignKey("type_lookup.id"), nullable=True),
    )
    op.add_column("test", sa.Column("prompt_id", GUID(), sa.ForeignKey("prompt.id"), nullable=True))
    for view, placements in _DOWN_AFTER.items():
        _rewrite_view(
            view,
            [
                (rf"^(\s*)t\.{after},\n", rf"\1t.{after},\n\1t.{column},\n")
                for after, column in placements
            ],
        )
