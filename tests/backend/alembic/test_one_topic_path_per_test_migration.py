"""The e4b7a1c9d3f6 migration: a test's category becomes its topic path's first part.

Downgrades first to get the old columns back, then upgrades over rows written the old way.
Runs on ``admin_test_db`` for the DDL; everything rolls back at teardown.
"""

import importlib.util
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from tests.backend.alembic.old_test_shape import old_test_shape

_MIGRATION_PATH = (
    Path(__file__).parent.parent.parent.parent
    / "apps/backend/src/rhesis/backend/alembic/versions"
    / "e4b7a1c9d3f6_one_topic_path_per_test.py"
)


def _load_migration(filename: str):
    spec = importlib.util.spec_from_file_location(filename[:12], _MIGRATION_PATH.parent / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration(_MIGRATION_PATH.name)
# Splits the paths this migration writes into levels; stepped back first.
_levels = _load_migration("b7e2c4d9a1f3_topic_levels.py")


@pytest.fixture
def migration_ops(admin_test_db):
    ctx = MigrationContext.configure(admin_test_db.connection())
    with Operations.context(ctx):
        old_test_shape.downgrade()
        _levels.downgrade()
        yield


def _named(conn, table, name, org_id, user_id) -> uuid.UUID:
    row_id = uuid.uuid4()
    conn.execute(
        sa.text(
            f"INSERT INTO {table} (id, name, organization_id, user_id) "
            "VALUES (:id, :name, :org, :user)"
        ),
        {"id": row_id, "name": name, "org": org_id, "user": user_id},
    )
    return row_id


def _test(conn, org_id, user_id, category_id, topic_id=None, metadata=None) -> uuid.UUID:
    row_id = uuid.uuid4()
    conn.execute(
        sa.text(
            "INSERT INTO test (id, organization_id, user_id, category_id, topic_id, "
            "test_metadata) VALUES (:id, :org, :user, :cat, :topic, CAST(:meta AS jsonb))"
        ),
        {
            "id": row_id,
            "org": org_id,
            "user": user_id,
            "cat": category_id,
            "topic": topic_id,
            "meta": metadata,
        },
    )
    return row_id


def _label(conn, test_id):
    return conn.execute(
        sa.text(
            "SELECT tp.name, t.origin FROM test t LEFT JOIN topic tp ON tp.id = t.topic_id "
            "WHERE t.id = :id"
        ),
        {"id": test_id},
    ).one()


@pytest.mark.unit
def test_folds_categories_into_topic_paths(
    admin_test_db, migration_ops, test_org_id, authenticated_user_id
):
    conn = admin_test_db.connection()
    _migration.downgrade()
    org, user = test_org_id, authenticated_user_id
    harmful = _named(conn, "category", "Harmful", org, user)
    harmless = _named(conn, "category", "Harmless", org, user)
    jailbreak = _named(conn, "topic", "Jailbreak", org, user)
    violence = _named(conn, "topic", "Harmful/Violence", org, user)

    garak = _test(conn, org, user, harmful, jailbreak, '{"source": "garak"}')
    prefixed = _test(conn, org, user, harmful, violence, '{"sources": [{"name": "doc"}]}')
    bare = _test(conn, org, user, harmless)
    twin = _test(conn, org, user, harmful, jailbreak)

    _migration.upgrade()

    assert tuple(_label(conn, garak)) == ("Harmful/Jailbreak", "probe")
    assert tuple(_label(conn, prefixed)) == ("Harmful/Violence", "document")
    assert tuple(_label(conn, bare)) == ("Harmless", None)
    # Both tests on Harmful + Jailbreak share one new topic.
    assert _label(conn, twin)[0] == "Harmful/Jailbreak"
    assert (
        conn.execute(
            sa.text(
                "SELECT count(*) FROM topic WHERE organization_id = :org "
                "AND name = 'Harmful/Jailbreak'"
            ),
            {"org": org},
        ).scalar_one()
        == 1
    )
    categories = conn.execute(
        sa.text("SELECT test_id, category_name FROM v_test_stats WHERE test_id IN (:a, :b)"),
        {"a": garak, "b": bare},
    ).all()
    assert dict(categories) == {garak: "Harmful", bare: "Harmless"}
