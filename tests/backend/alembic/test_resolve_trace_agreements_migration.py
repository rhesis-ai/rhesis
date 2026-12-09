"""e5b2c8d4f1a7 resolves trace agreements, and nothing else.

Drives ``upgrade()`` directly against the ``test_db`` connection inside an
``Operations.context``, so everything rolls back at teardown.
"""

import importlib.util
import os
import uuid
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
    / "apps/backend/src/rhesis/backend/alembic/versions/e5b2c8d4f1a7_resolve_trace_agreements.py"
)
AGREE = "Agreed with the automated result."


def _load():
    spec = importlib.util.spec_from_file_location("trace_agreements_under_test", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _status_id(conn, org_id) -> uuid.UUID:
    return conn.execute(
        sa.text(
            "INSERT INTO status (name, organization_id) "
            "VALUES (:name, CAST(:org AS uuid)) RETURNING id"
        ),
        {"name": f"Pass {uuid.uuid4().hex[:6]}", "org": org_id},
    ).scalar()


def _annotation(conn, org_id, user_id, status_id, entity_type, comments) -> uuid.UUID:
    return conn.execute(
        sa.text(
            """
            INSERT INTO annotation (
                entity_type, entity_id, target_type, status_id, comments,
                organization_id, user_id
            )
            VALUES (
                :entity_type, CAST(:entity_id AS uuid), 'trace', CAST(:status_id AS uuid),
                :comments, CAST(:org AS uuid), CAST(:user AS uuid)
            )
            RETURNING id
            """
        ),
        {
            "entity_type": entity_type,
            "entity_id": str(uuid.uuid4()),
            "status_id": str(status_id),
            "comments": comments,
            "org": org_id,
            "user": user_id,
        },
    ).scalar()


@pytest.mark.integration
def test_only_trace_agreements_are_resolved(test_db, test_org_id, authenticated_user_id):
    conn = test_db.connection()
    status_id = _status_id(conn, test_org_id)
    agreed = _annotation(conn, test_org_id, authenticated_user_id, status_id, "Trace", AGREE)
    written = _annotation(conn, test_org_id, authenticated_user_id, status_id, "Trace", "Wrong")
    other = _annotation(conn, test_org_id, authenticated_user_id, status_id, "TestResult", AGREE)

    with Operations.context(MigrationContext.configure(conn)):
        _load().upgrade()
    conn.execute(
        sa.text("SELECT set_config('app.current_organization', :org, true)"),
        {"org": str(test_org_id)},
    )

    rows = {
        row.id: row
        for row in conn.execute(
            sa.text("SELECT id, resolved, resolved_by_id FROM annotation WHERE id IN (:a, :b, :c)"),
            {"a": str(agreed), "b": str(written), "c": str(other)},
        )
    }
    assert rows[agreed].resolved is True
    assert str(rows[agreed].resolved_by_id) == str(authenticated_user_id)
    assert rows[written].resolved is False
    assert rows[other].resolved is False
