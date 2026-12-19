"""a6dd68a61b3d deletes the Test statuses no row points at."""

import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "drop_unused_test_statuses_a6dd68a61b3d",
    _VERSIONS / "a6dd68a61b3d_drop_unused_test_statuses.py",
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)


@pytest.mark.integration
def test_only_unused_test_statuses_go(
    monkeypatch, admin_test_db, test_org_id, authenticated_user_id
):
    db = admin_test_db
    entity_type = models.TypeLookup(
        type_name="EntityType",
        type_value="Test",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    db.add(entity_type)
    db.flush()

    def status(name):
        row = models.Status(
            name=name,
            entity_type_id=entity_type.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        db.add(row)
        db.flush()
        return row

    unused, used = status("New"), status("Review")
    db.add(
        models.TestSet(
            name="Keeps its status",
            status_id=used.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
    )
    db.flush()
    monkeypatch.setattr(_migration.op, "get_bind", lambda: db.connection(), raising=False)

    _migration.upgrade()

    left = db.execute(
        sa.text("SELECT id FROM status WHERE id IN (:a, :b)"), {"a": unused.id, "b": used.id}
    ).scalars()
    assert set(left) == {used.id}
