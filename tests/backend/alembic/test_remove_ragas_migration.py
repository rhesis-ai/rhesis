"""Checks for the Ragas removal migration.

Its ``upgrade()`` reads ``test_configuration``, which a later migration dropped, so it can
no longer be replayed at head. What stays checkable is that it ran, and the RLS handling
in its source.
"""

import importlib.util
import os
import re
from pathlib import Path

import pytest
import sqlalchemy as sa

RHESIS_SKIP_MIGRATIONS = os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in (
    "1",
    "true",
    "yes",
)

pytestmark = pytest.mark.skipif(
    RHESIS_SKIP_MIGRATIONS,
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_MIGRATION_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions"
    / "c2e403bfd18b_remove_ragas_metric_backend.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location(
        "remove_ragas_migration_under_test", _MIGRATION_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration_module()


@pytest.mark.integration
def test_head_schema_has_no_ragas_backend_type(admin_test_db):
    backend_type = (
        admin_test_db.connection()
        .execute(
            sa.text(
                "SELECT id FROM type_lookup"
                " WHERE type_name = 'BackendType' AND type_value = 'ragas'"
            )
        )
        .scalar()
    )
    assert backend_type is None


class TestRlsIsLiftedForEveryTableTouched:
    """Static checks -- Testcontainers runs as superuser, which bypasses RLS entirely.

    Every table this migration touches is FORCE ROW LEVEL SECURITY with a strict
    ``tenant_isolation`` policy built on ``current_setting('app.current_organization')``
    with no missing_ok argument. A migration binds no organization, so with RLS left on
    the statement raises ``unrecognized configuration parameter`` in production while
    passing here. Nothing at runtime can catch that, so assert on the source.
    """

    def test_every_written_table_has_rls_lifted(self):
        written = set()
        for statement in _migration.CLEANUP_STATEMENTS:
            match = re.search(r"\b(?:DELETE FROM|UPDATE)\s+([a-z_]+)", statement)
            assert match, f"could not read the target table out of: {statement[:60]}"
            written.add(match.group(1))

        missing = written - set(_migration.RLS_TABLES)
        assert not missing, f"RLS not lifted for tables this migration writes to: {missing}"

    def test_tables_read_without_being_written_are_covered(self):
        """``requirement`` is only read, by the orphan warning, and both type_lookup
        templates span every organization."""
        assert {"requirement", "type_lookup"} <= set(_migration.RLS_TABLES)

    def test_rls_is_restored_with_both_enable_and_force(self):
        source = _MIGRATION_PATH.read_text()
        assert "ENABLE ROW LEVEL SECURITY" in source
        assert "FORCE ROW LEVEL SECURITY" in source, (
            "re-enabling without FORCE would silently exempt the table owner"
        )
