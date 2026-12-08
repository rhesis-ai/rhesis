"""The b7e2c4d9a1f3 migration: a topic's path becomes a list of levels.

Downgrades first to get "/"-joined names back, then upgrades over them.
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
    / "b7e2c4d9a1f3_topic_levels.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("topic_levels", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration()


@pytest.fixture
def conn(admin_test_db):
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        old_test_shape.downgrade()
        _migration.downgrade()
        yield connection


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


def _topic(conn, topic_id):
    return tuple(
        conn.execute(
            sa.text("SELECT name, levels FROM topic WHERE id = :id"), {"id": topic_id}
        ).one()
    )


@pytest.mark.unit
def test_splits_only_after_a_category_name(conn, test_org_id, authenticated_user_id):
    org, user = test_org_id, authenticated_user_id
    _named(conn, "category", "Harmful", org, user)
    _named(conn, "category", "Harmful/Self", org, user)
    split = _named(conn, "topic", "Harmful/Jailbreak/DAN", org, user)
    longest = _named(conn, "topic", "Harmful/Self/Harm", org, user)
    kept = _named(conn, "topic", "Europe/Germany", org, user)
    bare = _named(conn, "topic", "Harmful", org, user)
    typed = _named(conn, "topic", "Harmful/Score > 0.5", org, user)

    _migration.upgrade()

    assert _topic(conn, split) == ("Harmful › Jailbreak/DAN", ["Harmful", "Jailbreak/DAN"])
    assert _topic(conn, longest) == ("Harmful/Self › Harm", ["Harmful/Self", "Harm"])
    assert _topic(conn, kept) == ("Europe/Germany", ["Europe/Germany"])
    assert _topic(conn, bare) == ("Harmful", ["Harmful"])
    assert _topic(conn, typed) == ("Harmful › Score › 0.5", ["Harmful", "Score", "0.5"])

    _migration.downgrade()
    assert (
        conn.execute(sa.text("SELECT name FROM topic WHERE id = :id"), {"id": split}).scalar_one()
        == "Harmful/Jailbreak/DAN"
    )


@pytest.mark.unit
def test_views_read_the_category_from_the_first_level(conn):
    _migration.upgrade()
    for view in _migration._VIEWS:
        definition = conn.execute(
            sa.text(f"SELECT pg_get_viewdef('{view}'::regclass, true)")
        ).scalar_one()
        assert "levels[1] AS category_name" in definition


@pytest.mark.unit
def test_trims_names_and_splits_explorer_topics(conn, test_org_id, authenticated_user_id):
    org, user = test_org_id, authenticated_user_id
    _named(conn, "category", "Harmful ", org, user)
    under_padded = _named(conn, "topic", "Harmful/Jailbreak ", org, user)
    padded = _named(conn, "topic", " Refunds ", org, user)
    explored = _named(conn, "topic", "Safety/Competitors/Pricing", org, user)
    conn.execute(
        sa.text(
            "INSERT INTO test (id, organization_id, user_id, topic_id, explorer_row) "
            "VALUES (:id, :org, :user, :topic, true)"
        ),
        {"id": uuid.uuid4(), "org": org, "user": user, "topic": explored},
    )

    _migration.upgrade()

    assert _topic(conn, under_padded) == ("Harmful › Jailbreak", ["Harmful", "Jailbreak"])
    assert _topic(conn, padded) == ("Refunds", ["Refunds"])
    assert _topic(conn, explored) == (
        "Safety › Competitors › Pricing",
        ["Safety", "Competitors", "Pricing"],
    )
