"""Store a topic's path as a list of levels

``topic.levels`` holds the path (``{Harmful,Jailbreak}``); ``topic.name`` becomes its
display form, the levels joined by " › ". A name that starts with one of the org's
category names and "/" (the paths e4b7a1c9d3f6 wrote) splits there: the category is
level 1 and the rest, as stored, level 2. An explorer topic splits on every "/". Any
other name is one level, "/" and all.
Every level then splits on "›" or " > ", as a typed path does in the app.
The stats views read the category from level 1.

Revision ID: b7e2c4d9a1f3
Revises: 8c1f4a2e9d73
Create Date: 2026-12-03
"""

import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "b7e2c4d9a1f3"
down_revision: Union[str, None] = "8c1f4a2e9d73"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IN_SCOPE = """
    t.organization_id = CAST(:org_id AS uuid)
    AND t.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""

# Row-level security hides other projects' categories, so every scope's are gathered first.
_CATEGORIES = "CREATE TEMP TABLE _level_category (organization_id uuid, name text)"

_GATHER = f"""
INSERT INTO _level_category
SELECT t.organization_id, btrim(t.name) FROM category t
WHERE {_IN_SCOPE} AND COALESCE(btrim(t.name), '') <> ''
"""

# The explorer always meant "/" as a level break, so its topics split on every "/".
_SPLIT = f"""
UPDATE topic t SET levels = CASE
    WHEN COALESCE(btrim(t.name), '') = '' THEN '{{}}'::text[]
    WHEN EXISTS (SELECT 1 FROM test x WHERE x.topic_id = t.id AND x.explorer_row) THEN ARRAY(
        SELECT btrim(p.part) FROM unnest(string_to_array(t.name, '/')) WITH ORDINALITY AS p(part, i)
        WHERE btrim(p.part) <> '' ORDER BY p.i)
    ELSE COALESCE(
        (SELECT ARRAY[c.name, btrim(substr(btrim(t.name), length(c.name) + 2))]
         FROM _level_category c
         WHERE c.organization_id = t.organization_id
           AND length(btrim(t.name)) > length(c.name) + 1
           AND left(btrim(t.name), length(c.name) + 1) = c.name || '/'
         ORDER BY length(c.name) DESC LIMIT 1),
        ARRAY[btrim(t.name)])
END
WHERE {_IN_SCOPE}
"""

# Split every level on "›" or " > " the way the app splits a typed path, so a stored name
# still matches the same name typed again.
_RESPLIT = rf"""
UPDATE topic t SET levels = ARRAY(
    SELECT btrim(s.part)
    FROM unnest(t.levels) WITH ORDINALITY AS l(level, i),
         regexp_split_to_table(l.level, '›|\s+>\s+') WITH ORDINALITY AS s(part, j)
    WHERE btrim(s.part) <> ''
    ORDER BY l.i, s.j
)
WHERE {_IN_SCOPE} AND t.name ~ '›|\s+>\s+'
"""

_NAME = f"""
UPDATE topic t SET name = array_to_string(t.levels, ' › ')
WHERE {_IN_SCOPE} AND cardinality(t.levels) > 0
  AND t.name IS DISTINCT FROM array_to_string(t.levels, ' › ')
"""

_UNSPLIT = f"""
UPDATE topic t SET name = array_to_string(t.levels, '/')
WHERE {_IN_SCOPE} AND cardinality(t.levels) > 1
"""

_VIEWS = ("v_test_stats", "v_test_result_stats", "v_metric_stats")
_BY_NAME = r"NULLIF\(split_part\(tp\.name\b.*?\) AS category_name"
_BY_LEVEL = "tp.levels[1] AS category_name"


def _each_scope(*statements: str) -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        for statement in statements:
            conn.execute(sa.text(statement), {"org_id": org_id, "project_id": project_id})


def _rewrite_views(pattern: str, replacement: str) -> None:
    """Recreate each stats view from its live definition with its category column swapped,
    keeping its grants."""
    conn = op.get_bind()
    for view in _VIEWS:
        definition = conn.execute(
            sa.text(f"SELECT pg_get_viewdef('{view}'::regclass, true)")
        ).scalar()
        definition, changed = re.subn(pattern, replacement, definition, count=1)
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


def upgrade() -> None:
    op.add_column(
        "topic",
        sa.Column("levels", postgresql.ARRAY(sa.Text()), nullable=False, server_default="{}"),
    )
    op.execute(_CATEGORIES)
    _each_scope(_GATHER)
    _each_scope(_SPLIT, _RESPLIT, _NAME)
    op.execute("DROP TABLE _level_category")
    _rewrite_views(_BY_NAME, _BY_LEVEL)


def downgrade() -> None:
    _rewrite_views(re.escape(_BY_LEVEL), "NULLIF(split_part(tp.name, '/', 1), '') AS category_name")
    _each_scope(_UNSPLIT)
    op.drop_column("topic", "levels")
