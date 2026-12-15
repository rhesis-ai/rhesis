"""Fold each test's category into its topic path; drop test priority and status

A test's category becomes its topic path's first part (``Harmful/Jailbreak``), so a test
is labelled by a requirement, one topic path and tags. Priority and test status go: no test
sets them to anything but the default. ``test.origin`` (document, trace, probe, import)
replaces ``source_id``. The stats views read the category from the topic path. The unused
``parent_id`` trees on topic and category go. A topic the fold leaves without tests is
soft-deleted, and a test set's ``topics`` list is rebuilt from its tests' new topics.

Downgrade restores the columns empty; the categories stay in the topic paths and the old
topics stay deleted.

Revision ID: e4b7a1c9d3f6
Revises: 5d2b8e4f1a63
Create Date: 2026-12-03
"""

import re
from typing import Callable, Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "e4b7a1c9d3f6"
down_revision: Union[str, None] = "5d2b8e4f1a63"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IN_SCOPE = """
    t.organization_id = CAST(:org_id AS uuid)
    AND t.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""

# The SDK's topic_path: the category first, unless the topic already starts with it.
_PATH = """
    CASE
        WHEN COALESCE(btrim(tp.name), '') = '' THEN btrim(c.name)
        WHEN btrim(tp.name) = btrim(c.name)
             OR left(btrim(tp.name), length(btrim(c.name)) + 1) = btrim(c.name) || '/'
        THEN btrim(tp.name)
        ELSE btrim(c.name) || '/' || btrim(tp.name)
    END
"""

_CATEGORIZED = f"""
    SELECT t.id AS test_id, t.organization_id, t.project_id, t.user_id,
           COALESCE(tp.status_id, c.status_id) AS status_id,
           COALESCE(tp.entity_type_id, c.entity_type_id) AS entity_type_id,
           {_PATH} AS path
    FROM test t
    JOIN _fold_label c ON c.id = t.category_id
    LEFT JOIN _fold_label tp ON tp.id = t.topic_id
    WHERE {_IN_SCOPE} AND COALESCE(btrim(c.name), '') <> ''
"""

# A test's category or topic may sit in another project, which row-level security hides
# from the test's scope, so every scope's names are gathered first.
_LABELS = """
CREATE TEMP TABLE _fold_label (
    id uuid PRIMARY KEY, name text, status_id uuid, entity_type_id uuid
)
"""

_GATHER = """
INSERT INTO _fold_label
SELECT id, name, status_id, entity_type_id FROM {table}
WHERE organization_id = CAST(:org_id AS uuid)
  AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
ON CONFLICT DO NOTHING
"""

_SAME_TOPIC = """
    tp.organization_id = x.organization_id
    AND tp.project_id IS NOT DISTINCT FROM x.project_id
    AND tp.name = x.path AND tp.deleted_at IS NULL
"""

_NEW_TOPICS = f"""
INSERT INTO topic (name, organization_id, project_id, user_id, status_id, entity_type_id,
                   nano_id)
SELECT DISTINCT ON (x.organization_id, x.project_id, x.path)
       x.path, x.organization_id, x.project_id, x.user_id, x.status_id, x.entity_type_id,
       substr(md5(random()::text || x.path), 1, 12)
FROM ({_CATEGORIZED}) x
WHERE NOT EXISTS (SELECT 1 FROM topic tp WHERE {_SAME_TOPIC})
"""

# The topics tests are moved off, the topics still in use after the move and each set's
# topics, gathered across scopes like the labels.
_FOLD_TABLES = (
    "CREATE TEMP TABLE _fold_old_topic (id uuid PRIMARY KEY)",
    "CREATE TEMP TABLE _fold_topic_in_use (id uuid PRIMARY KEY)",
    "CREATE TEMP TABLE _fold_set_topic (test_set_id uuid, topic_id uuid)",
)

_OLD_TOPICS = f"""
INSERT INTO _fold_old_topic
SELECT DISTINCT t.topic_id FROM test t JOIN _fold_label c ON c.id = t.category_id
WHERE {_IN_SCOPE} AND t.topic_id IS NOT NULL AND COALESCE(btrim(c.name), '') <> ''
ON CONFLICT DO NOTHING
"""

# Deleted tests count too, so a test restored later still has its topic.
_TOPICS_IN_USE = f"""
INSERT INTO _fold_topic_in_use
SELECT DISTINCT t.topic_id FROM test t WHERE {_IN_SCOPE} AND t.topic_id IS NOT NULL
ON CONFLICT DO NOTHING
"""

_SET_TOPICS = f"""
INSERT INTO _fold_set_topic
SELECT DISTINCT tts.test_set_id, t.topic_id
FROM test t JOIN test_test_set tts ON tts.test_id = t.id
WHERE {_IN_SCOPE} AND t.topic_id IS NOT NULL AND t.deleted_at IS NULL
"""

_RETIRE_TOPICS = f"""
UPDATE topic t SET deleted_at = now()
WHERE {_IN_SCOPE} AND t.deleted_at IS NULL
  AND t.id IN (SELECT id FROM _fold_old_topic)
  AND t.id NOT IN (SELECT id FROM _fold_topic_in_use)
"""

_REPOINT_SETS = f"""
UPDATE test_set t SET attributes = jsonb_set(t.attributes, '{{topics}}', COALESCE(
    (SELECT jsonb_agg(DISTINCT CAST(st.topic_id AS text)) FROM _fold_set_topic st
     WHERE st.test_set_id = t.id),
    '[]'::jsonb))
WHERE {_IN_SCOPE} AND jsonb_typeof(t.attributes -> 'topics') = 'array'
  AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(t.attributes -> 'topics') AS e(id)
              JOIN _fold_old_topic o ON CAST(o.id AS text) = e.id)
"""

_POINT_TESTS = f"""
UPDATE test SET topic_id = (
    SELECT tp.id FROM topic tp WHERE {_SAME_TOPIC} ORDER BY tp.created_at, tp.id LIMIT 1
)
FROM ({_CATEGORIZED}) x
WHERE test.id = x.test_id
"""

_ORIGIN = f"""
UPDATE test t SET origin = CASE
    WHEN t.test_metadata ->> 'source' = 'garak' THEN 'probe'
    WHEN t.source_id IS NOT NULL
         OR jsonb_array_length(CASE WHEN jsonb_typeof(t.test_metadata -> 'sources') = 'array'
                                    THEN t.test_metadata -> 'sources' END) > 0
    THEN 'document'
END
WHERE {_IN_SCOPE}
"""

_VIEWS = ("v_test_stats", "v_test_result_stats", "v_metric_stats")
_CATEGORY_JOIN = r"^\s*LEFT JOIN category c ON t\.category_id = c\.id AND [^\n]*\n"
_TOPIC_JOIN = r"^(\s*)LEFT JOIN topic tp ON t\.topic_id = tp\.id AND tp\.organization_id = (\w+)"
_PATH_CATEGORY = "NULLIF(split_part(tp.name, '/', 1), '') AS category_name"

# (pattern, replacement) per view, each matching once.
_UP = {
    "v_test_stats": [
        (r"^\s*t\.category_id,\n", ""),
        (r"^\s*t\.priority,\n", ""),
        (r"^\s*t\.status_id AS test_status_id,\n", ""),
    ],
    "v_test_result_stats": [
        (r"^\s*t\.status_id AS test_status_id,\n", ""),
        (r"^\s*t\.category_id,\n", ""),
        (r"^\s*t\.priority,\n", ""),
    ],
    "v_metric_stats": [(r"^\s*t\.category_id,\n", "")],
}


def _join_back(match: re.Match) -> str:
    indent, alias = match.group(1), match.group(2)
    return (
        f"{indent}LEFT JOIN category c ON t.category_id = c.id"
        f" AND c.organization_id = {alias}.organization_id\n{match.group(0)}"
    )


_DOWN = {
    "v_test_stats": [
        (r"^(\s*)t\.topic_id,\n", r"\1t.category_id,\n\1t.topic_id,\n"),
        (
            r"^(\s*)t\.prompt_id,\n",
            r"\1t.prompt_id,\n\1t.priority,\n\1t.status_id AS test_status_id,\n",
        ),
    ],
    "v_test_result_stats": [
        (
            r"^(\s*)trs\.status_id AS result_status_id,\n",
            r"\1trs.status_id AS result_status_id,\n\1t.status_id AS test_status_id,\n",
        ),
        (r"^(\s*)t\.topic_id,\n", r"\1t.category_id,\n\1t.topic_id,\n"),
        (r"^(\s*)t\.prompt_id,\n", r"\1t.prompt_id,\n\1t.priority,\n"),
    ],
    "v_metric_stats": [(r"^(\s*)t\.topic_id,\n", r"\1t.topic_id,\n\1t.category_id,\n")],
}


def _each_scope(*statements: str) -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        for statement in statements:
            conn.execute(sa.text(statement), {"org_id": org_id, "project_id": project_id})


def _rewrite_view(
    view: str, changes: Sequence[tuple[str, Union[str, Callable[[re.Match], str]]]]
) -> None:
    """Recreate the view from its live definition with each change applied once, keeping
    whatever other migrations changed and its grants."""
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


def upgrade() -> None:
    op.add_column("test", sa.Column("origin", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_test_origin", "test", "origin IN ('document', 'trace', 'probe', 'import')"
    )
    op.execute(_LABELS)
    _each_scope(_GATHER.format(table="category"), _GATHER.format(table="topic"))
    for table in _FOLD_TABLES:
        op.execute(table)
    _each_scope(_OLD_TOPICS, _NEW_TOPICS, _POINT_TESTS, _ORIGIN)
    _each_scope(_TOPICS_IN_USE, _SET_TOPICS)
    _each_scope(_RETIRE_TOPICS, _REPOINT_SETS)
    for table in ("_fold_label", "_fold_old_topic", "_fold_topic_in_use", "_fold_set_topic"):
        op.execute(f"DROP TABLE {table}")

    for view in _VIEWS:
        _rewrite_view(
            view,
            [
                *_UP[view],
                (r"\bc\.name AS category_name", _PATH_CATEGORY),
                (_CATEGORY_JOIN, ""),
            ],
        )

    for column in ("category_id", "priority", "status_id", "source_id"):
        op.drop_column("test", column)
    op.drop_column("topic", "parent_id")
    op.drop_column("category", "parent_id")


def downgrade() -> None:
    for table, column, target in (
        ("category", "parent_id", "category"),
        ("topic", "parent_id", "topic"),
        ("test", "category_id", "category"),
        ("test", "status_id", "status"),
        ("test", "source_id", "source"),
    ):
        op.add_column(table, sa.Column(column, sa.UUID(), nullable=True))
        op.create_foreign_key(f"{table}_{column}_fkey", table, target, [column], ["id"])
    op.create_index("ix_test_category_id", "test", ["category_id"])
    op.add_column("test", sa.Column("priority", sa.Integer(), nullable=True))

    for view in _VIEWS:
        _rewrite_view(
            view,
            [
                *_DOWN[view],
                (
                    r"NULLIF\(split_part\(tp\.name\b.*?\) AS category_name",
                    "c.name AS category_name",
                ),
                (_TOPIC_JOIN, _join_back),
            ],
        )

    op.drop_constraint("ck_test_origin", "test", type_="check")
    op.drop_column("test", "origin")
