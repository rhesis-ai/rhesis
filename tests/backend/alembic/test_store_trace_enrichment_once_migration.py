"""b4e8d2f6a9c1 moves each trace's newest enrichment blob onto its trace_usage row.

Drives ``downgrade()`` then ``upgrade()`` directly against the ``admin_test_db``
connection (``ALTER TABLE`` needs the table owner) inside an ``Operations.context``, so
everything rolls back at teardown.
"""

import importlib.util
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_MIGRATION_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions/b4e8d2f6a9c1_store_trace_enrichment_once.py"
)
_START = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)


def _load():
    spec = importlib.util.spec_from_file_location("enrichment_once_under_test", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _blob(cost):
    return {"costs": {"total_cost_usd": cost, "breakdown": []}}


def _span(conn, org_id, project_id, trace_id, processed_minutes, blob):
    conn.execute(
        sa.text(
            """
            INSERT INTO trace (
                trace_id, span_id, project_id, organization_id, environment, span_name,
                span_kind, start_time, end_time, duration_ms, status_code, attributes,
                events, links, resource, processed_at, enriched_data
            )
            VALUES (
                :trace_id, :span_id, CAST(:project AS uuid), CAST(:org AS uuid), 'development',
                'chat', 'INTERNAL', :start, :start, 0, 'OK', '{}', '[]', '[]', '{}',
                :processed, CAST(:blob AS jsonb)
            )
            """
        ),
        {
            "trace_id": trace_id,
            "span_id": uuid.uuid4().hex[:16],
            "project": project_id,
            "org": org_id,
            "start": _START,
            "processed": None
            if processed_minutes is None
            else _START + timedelta(minutes=processed_minutes),
            "blob": json.dumps(blob),
        },
    )


def _usage(conn, trace_id):
    return conn.execute(
        sa.text("SELECT enriched_data, total_cost_usd FROM trace_usage WHERE trace_id = :t"),
        {"t": trace_id},
    ).one_or_none()


def _project(conn, org_id) -> str:
    project_id = str(uuid.uuid4())
    conn.execute(
        sa.text("INSERT INTO project (id, name, organization_id) VALUES (:id, 'p', :org)"),
        {"id": project_id, "org": org_id},
    )
    return project_id


def _bind(conn, org_id, project_id):
    conn.execute(
        sa.text(
            "SELECT set_config('app.current_organization', :org, true), "
            "set_config('app.current_project', :project, true)"
        ),
        {"org": str(org_id), "project": str(project_id)},
    )


@pytest.mark.integration
def test_the_newest_blob_moves_to_the_usage_row(admin_test_db, test_org_id):
    conn = admin_test_db.connection()
    org_id = str(test_org_id)
    project_id = _project(conn, org_id)
    migration = _load()
    with Operations.context(MigrationContext.configure(conn)):
        migration.downgrade()
        _bind(conn, org_id, project_id)
        with_row, without_row = uuid.uuid4().hex, uuid.uuid4().hex
        _span(conn, org_id, project_id, with_row, 1, _blob(0.01))
        _span(conn, org_id, project_id, with_row, 5, _blob(0.02))
        _span(conn, org_id, project_id, without_row, 1, _blob(0.03))
        conn.execute(
            sa.text(
                "INSERT INTO trace_usage (organization_id, project_id, trace_id) "
                "VALUES (CAST(:org AS uuid), CAST(:project AS uuid), :trace_id)"
            ),
            {"org": org_id, "project": project_id, "trace_id": with_row},
        )

        migration.upgrade()
        _bind(conn, org_id, project_id)

    assert _usage(conn, with_row).enriched_data == _blob(0.02)
    # A trace without a usage row gets one, with its figures rolled up from the blob.
    assert tuple(_usage(conn, without_row)) == (_blob(0.03), 0.03)
    columns = sa.inspect(conn).get_columns("trace")
    assert "enriched_data" not in {column["name"] for column in columns}


@pytest.mark.integration
def test_downgrade_copies_the_blob_back_onto_every_span(admin_test_db, test_org_id):
    conn = admin_test_db.connection()
    org_id = str(test_org_id)
    project_id = _project(conn, org_id)
    trace_id = uuid.uuid4().hex
    migration = _load()
    with Operations.context(MigrationContext.configure(conn)):
        migration.downgrade()
        _bind(conn, org_id, project_id)
        _span(conn, org_id, project_id, trace_id, 1, _blob(0.01))
        # Stored after the trace was enriched: no blob of its own yet.
        _span(conn, org_id, project_id, trace_id, None, {})
        migration.upgrade()
        migration.downgrade()
        _bind(conn, org_id, project_id)

        blobs = conn.execute(
            sa.text("SELECT enriched_data FROM trace WHERE trace_id = :t"), {"t": trace_id}
        ).scalars()
        assert list(blobs) == [_blob(0.01), _blob(0.01)]
        migration.upgrade()
