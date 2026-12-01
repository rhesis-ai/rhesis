"""The partial indexes a group of runs is read by: present at head, and they round-trip."""

import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"


def _load(filename: str):
    spec = importlib.util.spec_from_file_location(f"mig_{filename[:12]}", _VERSIONS / filename)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load("b7e4c1a9d320_index_test_run_batch_attributes.py")


@pytest.fixture
def conn(admin_test_db):
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        yield connection


def _definitions(conn) -> dict[str, str]:
    rows = conn.execute(
        sa.text(
            "SELECT indexname, indexdef FROM pg_indexes "
            "WHERE tablename = 'test_run' AND indexname = ANY(:names)"
        ),
        {"names": list(_migration.INDEXED_KEYS.values())},
    ).all()
    return {name: definition for name, definition in rows}


def test_head_has_one_partial_index_per_key(conn):
    definitions = _definitions(conn)

    assert set(definitions) == set(_migration.INDEXED_KEYS.values())
    for key, name in _migration.INDEXED_KEYS.items():
        # Indexing the text the reads compare, over only the runs started in a group.
        assert f"attributes ->> '{key}'" in definitions[name]
        # NOT NULL, not `?`: a query saying `->> = x` implies this predicate, so the
        # partial index applies without the caller spelling out an extra condition.
        assert f"(attributes ->> '{key}'::text) IS NOT NULL" in definitions[name]


def test_round_trip(conn):
    _migration.downgrade()
    assert _definitions(conn) == {}

    _migration.upgrade()
    _migration.upgrade()  # IF NOT EXISTS
    assert set(_definitions(conn)) == set(_migration.INDEXED_KEYS.values())
