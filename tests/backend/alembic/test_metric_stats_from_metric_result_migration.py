"""80adc3d3a157: v_metric_stats reads metric_result, and gives what it gave before.

Runs inside the ``admin_test_db`` transaction, so every DDL rolls back at teardown.
"""

import importlib.util
import json
import os
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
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
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load("80adc3d3a157_metric_stats_from_metric_result.py")
_backfill = _load("8cce560cced1_backfill_metric_result.py")
# Appended a column to v_metric_stats since, which a replace-in-place can't take away.
_errored = _load("c3f7a9e15d82_metric_result_errored.py")

# Every column v_metric_stats had before it read metric_result.
_OLD_COLUMNS = (
    "test_result_id, organization_id, test_run_id, test_id, requirement_id, created_at, "
    "metric_name, has_override, automated_success, effective_success, topic_id, category_id, "
    "requirement_name, topic_name, category_name, test_run_name, test_set_id, test_set_name, "
    "endpoint_id, endpoint_name, score, impact_id, impact_name, requirement_parent_id, "
    "requirement_parent_name"
)


@pytest.fixture
def conn(admin_test_db, monkeypatch):
    # The tests roll back at the end, so nothing may commit as c3f7a9e15d82 does.
    monkeypatch.setattr(MigrationContext, "autocommit_block", nullcontext)
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        _errored.downgrade()
        yield connection
        _errored.upgrade()


def _insert(conn, table: str, **values) -> uuid.UUID:
    values.setdefault("id", uuid.uuid4())
    columns = ", ".join(f'"{c}"' for c in values)
    params = ", ".join(f":{c}" for c in values)
    conn.execute(sa.text(f'INSERT INTO "{table}" ({columns}) VALUES ({params})'), values)
    return values["id"]


def _snapshot(conn, view: str) -> dict:
    rows = conn.execute(
        sa.text(
            "SELECT c.relname, pg_get_viewdef(c.oid), COALESCE(c.reloptions, '{}'), relacl::text"
            " FROM pg_class c WHERE c.relname = :view AND c.relkind = 'v'"
        ),
        {"view": view},
    ).fetchall()
    return {name: (definition, list(options), acl) for name, definition, options, acl in rows}


def _rows(conn, org_id) -> list:
    return [
        tuple(row)
        for row in conn.execute(
            sa.text(
                f"SELECT {_OLD_COLUMNS} FROM v_metric_stats WHERE organization_id = :org"  # noqa: S608
                " ORDER BY test_result_id, metric_name"
            ),
            {"org": org_id},
        )
    ]


@pytest.fixture
def seeded(conn):
    """Two results of one test, with passing, failing, overridden, not applicable and
    categorical metrics, plus a result whose test was deleted."""
    org = _insert(conn, "organization", name=f"metric-stats-{uuid.uuid4().hex[:8]}")
    topic = _insert(conn, "topic", name="Refunds", organization_id=org)
    requirement = _insert(conn, "requirement", name="Refund policy", organization_id=org)
    test = _insert(conn, "test", organization_id=org, topic_id=topic, requirement_id=requirement)
    gone = _insert(conn, "test", organization_id=org, deleted_at=datetime.now(timezone.utc))
    metrics = {
        "metrics": {
            "Accuracy": {"is_successful": True, "score": 0.9},
            "Policy": {
                "is_successful": True,
                "score": 1.0,
                "override": {"original_value": False, "annotation_id": "a"},
            },
            "Tone": {"is_successful": False, "score": "rude"},
            "Retrieval": {"is_successful": None, "not_applicable": True, "reason": "none"},
            "Legacy": {"score": 1.0},
        }
    }
    for test_id in (test, test, gone):
        _insert(
            conn,
            "test_result",
            organization_id=org,
            test_id=test_id,
            test_metrics=json.dumps(metrics),
        )
    _backfill.upgrade()
    return org


def test_the_new_view_gives_the_rows_the_old_one_did(conn, seeded):
    new_rows = _rows(conn, seeded)

    _migration.downgrade()
    old_rows = _rows(conn, seeded)
    _migration.upgrade()

    assert len(new_rows) == 8  # two results x four metrics with a verdict key
    assert new_rows == old_rows


def test_round_trip_restores_both_definitions_and_grants(conn):
    head = _snapshot(conn, "v_metric_stats")

    _migration.downgrade()
    assert _snapshot(conn, "v_metric_unit_stats") == {}
    previous = _snapshot(conn, "v_metric_stats")
    assert previous["v_metric_stats"][2] == head["v_metric_stats"][2]  # grants kept

    _migration.upgrade()
    assert _snapshot(conn, "v_metric_stats") == head
    assert _snapshot(conn, "v_metric_unit_stats")["v_metric_unit_stats"][1] == [
        "security_invoker=true"
    ]
