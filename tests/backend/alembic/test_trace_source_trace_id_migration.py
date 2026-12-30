"""trace.source_trace_id: turns that moved before the column existed get it, and it has an index."""

import importlib.util
import os
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from rhesis.backend.app.constants import AISpanAttributes
from tests.backend.alembic.test_metric_stats_from_metric_result_migration import _insert
from tests.backend.alembic.test_trace_span_type_migration import _insert_trace
from tests.backend.testcontainers_setup import APP_USER

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions/8b5de7ea17ee_add_trace_source_trace_id.py"
)
_spec = importlib.util.spec_from_file_location("mig_8b5de7ea17ee", _PATH)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)


@pytest.fixture
def conn(admin_test_db, monkeypatch):
    connection = admin_test_db.connection()

    @contextmanager
    def as_the_app(_context):
        """In the test's transaction, and with row-level security on, as for an owner without
        BYPASSRLS."""
        connection.execute(sa.text(f'SET LOCAL ROLE "{APP_USER}"'))
        yield
        connection.execute(sa.text("RESET ROLE"))

    monkeypatch.setattr(MigrationContext, "autocommit_block", as_the_app)
    # CONCURRENTLY can't run in a transaction.
    monkeypatch.setattr(_migration, "_create_index", lambda _conn: None)
    with Operations.context(MigrationContext.configure(connection)):
        yield connection


def test_moved_spans_get_the_id_they_arrived_with(
    conn, test_org_id, authenticated_user_id, monkeypatch
):
    monkeypatch.setattr(_migration, "_BATCH_SIZE", 1)
    moved = {uuid.uuid4().hex for _ in range(3)}
    projects = [
        _insert(
            conn,
            "project",
            name=f"Moved turns {uuid.uuid4().hex[:8]}",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        for _ in range(2)
    ]
    for project_id in projects:
        for value in (*moved, "not a trace id", "A" * 32, "a" * 33):
            attributes = {AISpanAttributes.SOURCE_TRACE_ID: value}
            _insert_trace(conn, project_id=project_id, org_id=test_org_id, attributes=attributes)
    filled = sa.text(
        "SELECT source_trace_id, count(*) FROM trace "
        "WHERE source_trace_id IS NOT NULL AND project_id = ANY(:projects) GROUP BY 1"
    ).bindparams(projects=projects)

    _migration.downgrade()
    for _ in range(2):  # a rerun changes nothing
        _migration.upgrade()
        assert dict(conn.execute(filled).tuples().all()) == dict.fromkeys(moved, 2)


def test_head_has_the_partial_index(admin_test_db):
    definition = admin_test_db.execute(
        sa.text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_trace_source_trace_id'")
    ).scalar()

    assert definition.endswith("(source_trace_id) WHERE (source_trace_id IS NOT NULL)")
