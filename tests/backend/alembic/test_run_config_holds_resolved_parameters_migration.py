"""Data checks for the migration that moves a run's resolved parameters into its run_config.

Downgrades inside the test transaction, seeds runs the way the old code wrote them, then
upgrades again, so everything rolls back.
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

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
        reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
    ),
]

_PATH = (
    Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions/"
    "5d2b8e4f1a63_run_config_holds_resolved_parameters.py"
)
_spec = importlib.util.spec_from_file_location("run_config_holds_parameters_under_test", _PATH)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)

_RESOLVED = {
    "parameters": {"model": "gpt-4o"},
    "parameter_version": "v2",
    "parameter_experiment_id": str(uuid.uuid4()),
    "parameter_source": "environment",
    "parameter_schema": {"fields": []},
    "parameter_experiment_name": "Greenfield",
    "parameter_experiment_visibility": "shared",
}


@pytest.fixture
def conn(admin_test_db):
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        yield connection


@pytest.fixture
def ids(conn, test_org_id, authenticated_user_id):
    project = conn.execute(
        sa.text(
            "INSERT INTO project (name, organization_id, user_id) VALUES "
            "(:n, CAST(:org AS uuid), CAST(:usr AS uuid)) RETURNING id"
        ),
        {"n": f"p {uuid.uuid4().hex[:8]}", "org": test_org_id, "usr": authenticated_user_id},
    ).scalar()
    return {"org": test_org_id, "usr": authenticated_user_id, "project": str(project)}


def _run(conn, ids, *, attributes=None, run_config=None) -> str:
    return str(
        conn.execute(
            sa.text(
                "INSERT INTO test_run (organization_id, user_id, project_id, attributes, "
                "run_config) VALUES (CAST(:org AS uuid), CAST(:usr AS uuid), "
                "CAST(:project AS uuid), CAST(:attrs AS jsonb), CAST(:config AS jsonb)) "
                "RETURNING id"
            ),
            {
                **ids,
                "attrs": json.dumps(attributes or {}),
                "config": None if run_config is None else json.dumps(run_config),
            },
        ).scalar()
    )


def _stored(conn, run_id: str):
    return (
        conn.execute(
            sa.text("SELECT attributes, run_config FROM test_run WHERE id = CAST(:id AS uuid)"),
            {"id": run_id},
        )
        .mappings()
        .one()
    )


def _indexes(conn) -> set:
    return set(
        conn.execute(
            sa.text("SELECT indexname FROM pg_indexes WHERE tablename = 'test_run'")
        ).scalars()
    )


def test_the_resolved_parameters_move_into_run_config(conn, ids):
    _migration.downgrade()
    run_id = _run(
        conn,
        ids,
        attributes={**_RESOLVED, "parameter_source_label": "production", "total_tests": 3},
        run_config={"parameters_ref": {"experiment_id": _RESOLVED["parameter_experiment_id"]}},
    )
    bare = _run(conn, ids, attributes={**_RESOLVED})

    _migration.upgrade()

    stored = _stored(conn, run_id)
    assert stored["attributes"] == {"total_tests": 3}
    assert stored["run_config"] == {
        "parameters_ref": {"experiment_id": _RESOLVED["parameter_experiment_id"]},
        **_RESOLVED,
        "parameter_source_environment": "production",
    }
    assert _stored(conn, bare)["run_config"] == _RESOLVED
    assert "ix_test_run_parameter_version" in _indexes(conn)
    assert "ix_test_run_attr_parameter_version" not in _indexes(conn)


def test_a_run_without_parameters_is_left_alone(conn, ids):
    _migration.downgrade()
    run_id = _run(conn, ids, attributes={"total_tests": 1}, run_config={"x": 1})

    _migration.upgrade()

    assert dict(_stored(conn, run_id)) == {"attributes": {"total_tests": 1}, "run_config": {"x": 1}}


def test_downgrade_moves_them_back(conn, ids):
    run_id = _run(conn, ids, attributes={"total_tests": 2}, run_config={"x": 1, **_RESOLVED})

    _migration.downgrade()

    assert dict(_stored(conn, run_id)) == {
        "attributes": {"total_tests": 2, **_RESOLVED},
        "run_config": {"x": 1},
    }
    assert "ix_test_run_attr_parameter_version" in _indexes(conn)
    _migration.upgrade()
