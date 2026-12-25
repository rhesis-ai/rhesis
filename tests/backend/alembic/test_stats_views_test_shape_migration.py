"""Round trip for b37df114a85a, which gives the stats views each test's shape.

Runs inside the ``admin_test_db`` transaction, so every DDL rolls back at teardown.
"""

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
_VIEWS = ("v_test_result_stats", "v_metric_stats", "v_test_stats")
_spec = importlib.util.spec_from_file_location(
    "mig_b37df114a85a", _VERSIONS / "b37df114a85a_stats_views_test_shape.py"
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)
_messages_spec = importlib.util.spec_from_file_location(
    "mig_d072a99a1844", _VERSIONS / "d072a99a1844_tests_as_messages.py"
)
_messages = importlib.util.module_from_spec(_messages_spec)
_messages_spec.loader.exec_module(_messages)


def _snapshot(conn) -> dict:
    rows = conn.execute(
        sa.text(
            "SELECT relname, pg_get_viewdef(oid), COALESCE(reloptions, '{}'), relacl::text"
            " FROM pg_class WHERE relname = ANY(:views) AND relkind = 'v'"
        ),
        {"views": list(_VIEWS)},
    ).fetchall()
    return {name: (definition, list(options), acl) for name, definition, options, acl in rows}


def _shape_columns(conn) -> set:
    rows = conn.execute(
        sa.text(
            "SELECT table_name FROM information_schema.columns"
            " WHERE table_name = ANY(:views) AND column_name IN ('simulate', 'sent_turns')"
        ),
        {"views": list(_VIEWS)},
    ).scalars()
    return set(rows)


@pytest.mark.integration
def test_downgrade_then_upgrade_restores_the_views(admin_test_db):
    conn = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(conn)):
        # The views as this migration left them, before d072a99a1844 renamed the columns.
        _messages.schema_downgrade(conn)
        head = _snapshot(conn)
        _migration.downgrade()
        before = _snapshot(conn)
        assert _shape_columns(conn) == set()
        assert {v: (o, a) for v, (_, o, a) in before.items()} == {
            v: (o, a) for v, (_, o, a) in head.items()
        }

        _migration.upgrade()

    assert _snapshot(conn) == head
    assert _shape_columns(conn) == set(_VIEWS)
