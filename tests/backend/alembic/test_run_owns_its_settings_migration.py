"""Data checks for the migration that moves run settings onto the run.

Downgrades to the old schema inside the test transaction, seeds configurations and runs
the way the old code wrote them, then upgrades again, so everything rolls back.
"""

import importlib.util
import json
import os
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from tests.backend.alembic.old_test_shape import old_test_shape

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
        reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
    ),
]

_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions/16aa4bacd2e3_run_owns_its_settings.py"
)
_spec = importlib.util.spec_from_file_location("run_owns_its_settings_under_test", _PATH)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)

_TIMETABLE = {"name": "Nightly", "rrule": "FREQ=DAILY", "next_run_at": "2030-01-01T00:00:00Z"}


@pytest.fixture
def conn(admin_test_db):
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        old_test_shape.downgrade()
        yield connection


def _one(conn, sql: str, **params):
    return conn.execute(sa.text(sql), params).scalar()


def _row(conn, sql: str, **params):
    return conn.execute(sa.text(sql), params).mappings().one()


@pytest.fixture
def old_schema(conn, test_org_id, authenticated_user_id):
    """The schema before the migration, with a project, endpoint and test set seeded."""
    _migration.downgrade()
    ids = {"org": test_org_id, "usr": authenticated_user_id}
    ids["project"] = str(
        _one(
            conn,
            "INSERT INTO project (name, organization_id, user_id) VALUES "
            "(:n, CAST(:org AS uuid), CAST(:usr AS uuid)) RETURNING id",
            n=f"p {uuid.uuid4().hex[:8]}",
            **ids,
        )
    )
    ids["endpoint"] = str(
        _one(
            conn,
            """
            INSERT INTO endpoint (name, connection_type, environment, config_source,
                response_format, project_id, organization_id, user_id)
            VALUES (:n, 'REST', 'development', 'manual', 'json', CAST(:project AS uuid),
                CAST(:org AS uuid), CAST(:usr AS uuid))
            RETURNING id
            """,
            n=f"e {uuid.uuid4().hex[:8]}",
            **ids,
        )
    )
    ids["test_set"] = str(
        _one(
            conn,
            "INSERT INTO test_set (name, project_id, organization_id, user_id) VALUES "
            "(:n, CAST(:project AS uuid), CAST(:org AS uuid), CAST(:usr AS uuid)) RETURNING id",
            n=f"s {uuid.uuid4().hex[:8]}",
            **ids,
        )
    )
    return ids


def _status(conn, ids, name: str) -> str:
    """A schedule status the way the old code made it, under the TestConfiguration type."""
    entity_type = _one(
        conn,
        "INSERT INTO type_lookup (type_name, type_value, organization_id, user_id) "
        "VALUES ('EntityType', 'TestConfiguration', CAST(:org AS uuid), CAST(:usr AS uuid)) "
        "RETURNING id",
        **ids,
    )
    return str(
        _one(
            conn,
            "INSERT INTO status (name, organization_id, entity_type_id) "
            "VALUES (:n, CAST(:org AS uuid), :et) RETURNING id",
            n=name,
            et=entity_type,
            **ids,
        )
    )


def _configuration(conn, ids, attributes, *, test_set=True, status=None) -> str:
    return str(
        _one(
            conn,
            """
            INSERT INTO test_configuration (endpoint_id, test_set_id, project_id,
                organization_id, user_id, status_id, attributes)
            VALUES (CAST(:endpoint AS uuid), CAST(:ts AS uuid), CAST(:project AS uuid),
                CAST(:org AS uuid), CAST(:usr AS uuid), CAST(:status AS uuid),
                CAST(:attrs AS jsonb))
            RETURNING id
            """,
            ts=ids["test_set"] if test_set else None,
            status=status,
            attrs=json.dumps(attributes),
            **ids,
        )
    )


def _run(conn, ids, configuration_id, attributes=None) -> str:
    return str(
        _one(
            conn,
            "INSERT INTO test_run (test_configuration_id, organization_id, user_id, attributes) "
            "VALUES (CAST(:tc AS uuid), CAST(:org AS uuid), CAST(:usr AS uuid), "
            "CAST(:attrs AS jsonb)) RETURNING id",
            tc=configuration_id,
            attrs=json.dumps(attributes or {}),
            **ids,
        )
    )


def _schedule(conn, schedule_id: str):
    return _row(
        conn, "SELECT * FROM test_run_schedule WHERE id = CAST(:id AS uuid)", id=schedule_id
    )


def _test_run(conn, run_id: str):
    return _row(conn, "SELECT * FROM test_run WHERE id = CAST(:id AS uuid)", id=run_id)


def test_head_has_the_dispatcher_index(conn):
    assert _one(conn, "SELECT 1 FROM pg_indexes WHERE indexname = 'ix_test_run_schedule_scheduled'")


class TestSchedules:
    def test_a_schedule_keeps_its_id_state_and_settings(self, conn, old_schema):
        config = _configuration(
            conn,
            old_schema,
            {
                "schedule": _TIMETABLE,
                "execution_mode": "Sequential",
                "run_preflight_checks": True,
                "configuration_id": "stale",
            },
            status=_status(conn, old_schema, "Scheduled"),
        )

        _migration.upgrade()

        schedule = _schedule(conn, config)
        assert schedule["status"] == "Scheduled"
        assert schedule["timetable"] == _TIMETABLE
        assert str(schedule["test_set_id"]) == old_schema["test_set"]
        assert schedule["run_config"] == {
            "execution_mode": "Sequential",
            "run_preflight_checks": True,
        }

    def test_a_paused_schedule_stays_paused(self, conn, old_schema):
        config = _configuration(
            conn,
            old_schema,
            {"schedule": _TIMETABLE},
            status=_status(conn, old_schema, "Paused"),
        )

        _migration.upgrade()

        assert _schedule(conn, config)["status"] == "Paused"

    def test_a_batch_schedule_keeps_its_tag(self, conn, old_schema):
        config = _configuration(
            conn,
            old_schema,
            {"schedule": _TIMETABLE, "batch_set_tag": "nightly"},
            test_set=False,
            status=_status(conn, old_schema, "Scheduled"),
        )

        _migration.upgrade()

        schedule = _schedule(conn, config)
        assert schedule["test_set_tag"] == "nightly"
        assert schedule["test_set_id"] is None

    def test_a_configuration_with_no_target_is_not_a_schedule(self, conn, old_schema):
        config = _configuration(
            conn, old_schema, {"schedule": _TIMETABLE, "batch_set_tag": None}, test_set=False
        )

        _migration.upgrade()

        assert not _one(
            conn, "SELECT 1 FROM test_run_schedule WHERE id = CAST(:id AS uuid)", id=config
        )


class TestRuns:
    def test_the_runs_own_snapshot_wins_over_its_configuration(self, conn, old_schema):
        config = _configuration(
            conn,
            old_schema,
            {"schedule": _TIMETABLE, "execution_mode": "Parallel", "metrics_source": "test_set"},
            status=_status(conn, old_schema, "Scheduled"),
        )
        run = _run(conn, old_schema, config, {"run_config": {"execution_mode": "Sequential"}})

        _migration.upgrade()

        row = _test_run(conn, run)
        assert row["run_config"] == {"execution_mode": "Sequential", "metrics_source": "test_set"}
        assert str(row["endpoint_id"]) == old_schema["endpoint"]
        assert str(row["test_set_id"]) == old_schema["test_set"]
        assert str(row["schedule_id"]) == config
        assert str(row["project_id"]) == old_schema["project"]
        assert "run_config" not in row["attributes"]

    def test_json_null_attributes_give_empty_settings(self, conn, old_schema):
        config = _configuration(conn, old_schema, None)
        run = _one(
            conn,
            "INSERT INTO test_run (test_configuration_id, organization_id, user_id, attributes) "
            "VALUES (CAST(:tc AS uuid), CAST(:org AS uuid), CAST(:usr AS uuid), "
            "CAST('null' AS jsonb)) RETURNING id",
            tc=config,
            **old_schema,
        )
        snapshot_null = _run(conn, old_schema, config, {"run_config": None, "trigger": "manual"})

        _migration.upgrade()

        assert _test_run(conn, str(run))["run_config"] == {}
        row = _test_run(conn, snapshot_null)
        assert row["run_config"] == {}
        assert row["attributes"] == {"trigger": "manual"}

    def test_stats_views_no_longer_read_the_configuration(self, conn, old_schema):
        _migration.upgrade()

        for view in _migration._VIEWS:
            body = _one(conn, f"SELECT pg_get_viewdef('{view}'::regclass, true)")
            assert "test_configuration" not in body, view


class TestCapabilities:
    def test_custom_roles_get_the_schedule_capability_they_held_through_test_runs(
        self, conn, old_schema
    ):
        role = _one(
            conn,
            "INSERT INTO role (name, organization_id) VALUES (:n, CAST(:org AS uuid)) RETURNING id",
            n=f"custom {uuid.uuid4().hex[:8]}",
            **old_schema,
        )
        conn.execute(
            sa.text(
                "INSERT INTO role_permission (role_id, permission_id) "
                "SELECT :role, id FROM permission WHERE name = 'test_run:update'"
            ),
            {"role": role},
        )

        _migration.upgrade()

        granted = conn.execute(
            sa.text(
                "SELECT p.name FROM role_permission rp JOIN permission p "
                "ON p.id = rp.permission_id WHERE rp.role_id = :role"
            ),
            {"role": role},
        ).scalars()
        assert "test_run_schedule:update" in set(granted)


class TestDowngrade:
    def test_schedule_state_and_runs_without_an_endpoint_survive(self, conn, old_schema):
        config = _configuration(
            conn,
            old_schema,
            {"schedule": _TIMETABLE},
            status=_status(conn, old_schema, "Scheduled"),
        )
        _migration.upgrade()
        conn.execute(
            sa.text(
                "INSERT INTO test_run (organization_id, user_id) "
                "VALUES (CAST(:org AS uuid), CAST(:usr AS uuid))"
            ),
            old_schema,
        )

        _migration.downgrade()

        status = _one(
            conn,
            "SELECT s.name FROM test_configuration tc JOIN status s ON s.id = tc.status_id "
            "WHERE tc.id = CAST(:id AS uuid)",
            id=config,
        )
        assert status == "Scheduled"
        _migration.upgrade()
