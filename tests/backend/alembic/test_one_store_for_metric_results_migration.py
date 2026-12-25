"""3e6b1c9d4f20: metric_result becomes the one store of verdicts.

Runs ``downgrade()`` first to reach the old schema (the suite is at head), seeds results the
old way, then upgrades, all on the ``admin_test_db`` connection, so it rolls back at teardown.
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

from tests.backend.alembic.old_test_shape import tests_as_messages, views_read_shape

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "one_store_3e6b1c9d4f20", _VERSIONS / "3e6b1c9d4f20_one_store_for_metric_results.py"
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)

STAMPED_ID = str(uuid.uuid4())
LONG_REASON = "x" * 5000
TEST_METRICS = {
    "execution_time": 12.5,
    "metrics": {
        "Refunds": {
            "is_successful": True,
            "score": 0.0,
            "reason": LONG_REASON,
            "threshold": 0.5,
            "metric_id": STAMPED_ID,
            "spans": [{"span_id": "c" * 16, "name": "issue_refund", "is_successful": False}],
            "override": {"original_value": False, "annotation_id": "a"},
        },
    },
}
TURN_METRICS = {"turn_metrics": {"metrics": {"Tone": {"is_successful": False, "backend": "x"}}}}


@pytest.fixture
def conn(admin_test_db):
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        # The stats views read test_spec, which this downgrade drops.
        tests_as_messages.schema_downgrade(connection)
        views_read_shape.downgrade()
        _migration.downgrade()
        yield connection


@pytest.fixture
def seeded(conn, test_org_id, authenticated_user_id):
    ids = {"org": test_org_id, "user": authenticated_user_id}
    project = conn.execute(
        sa.text(
            "INSERT INTO project (name, organization_id, user_id)"
            " VALUES ('One store', CAST(:org AS uuid), CAST(:user AS uuid)) RETURNING id"
        ),
        ids,
    ).scalar()
    ids["project"] = str(project)
    test = conn.execute(
        sa.text(
            "INSERT INTO test (turns, expect, organization_id, user_id, project_id)"
            " VALUES (CAST(:turns AS jsonb), CAST(:expect AS jsonb), CAST(:org AS uuid),"
            " CAST(:user AS uuid), CAST(:project AS uuid)) RETURNING id"
        ),
        {
            **ids,
            "turns": json.dumps([{"input": "Hi", "expect": {"response": "Hello"}}]),
            "expect": json.dumps({"contract": {"criteria": ["polite"]}}),
        },
    ).scalar()
    ids["result"] = conn.execute(
        sa.text(
            "INSERT INTO test_result (test_id, organization_id, user_id, project_id, test_metrics)"
            " VALUES (:test, CAST(:org AS uuid), CAST(:user AS uuid), CAST(:project AS uuid),"
            " CAST(:metrics AS jsonb)) RETURNING id"
        ),
        {**ids, "test": test, "metrics": json.dumps(TEST_METRICS)},
    ).scalar()
    conn.execute(
        sa.text(
            """
            INSERT INTO trace (
                trace_id, span_id, project_id, organization_id, environment, span_name,
                span_kind, start_time, end_time, duration_ms, status_code, attributes, events,
                links, resource, trace_metrics
            ) VALUES (
                :trace, :span, CAST(:project AS uuid), CAST(:org AS uuid), 'production',
                'function.chat', 'INTERNAL', now(), now(), 1.0, 'OK', '{}', '[]', '[]', '{}',
                CAST(:metrics AS jsonb)
            )
            """
        ),
        {**ids, "trace": "t" * 32, "span": "s" * 16, "metrics": json.dumps(TURN_METRICS)},
    )
    return ids


def _rows(conn, **where):
    clauses = " AND ".join(f"{key} = :{key}" for key in where)
    statement = f"SELECT * FROM metric_result WHERE {clauses} ORDER BY level"  # noqa: S608
    return conn.execute(sa.text(statement), where).mappings().all()


def _columns(conn, table):
    statement = "SELECT column_name FROM information_schema.columns WHERE table_name = :t"
    return {row[0] for row in conn.execute(sa.text(statement), {"t": table})}


@pytest.mark.integration
class TestOneStore:
    def test_rows_take_what_only_the_jsonb_held(self, conn, seeded):
        _migration.upgrade()

        metric, unit = _rows(conn, test_result_id=seeded["result"])
        assert (metric["level"], unit["level"]) == ("metric", "unit")
        assert metric["reason"] == LONG_REASON
        assert metric["details"]["threshold"] == 0.5
        assert metric["override"] == {"original_value": False, "annotation_id": "a"}
        assert str(metric["metric_id"]) == STAMPED_ID == str(unit["metric_id"])
        assert unit["details"]["name"] == "issue_refund"
        (turn,) = _rows(conn, trace_id="t" * 32)
        assert turn["details"] == {"backend": "x"}

    def test_each_result_gets_the_test_as_it_ran(self, conn, seeded):
        _migration.upgrade()

        spec = conn.execute(
            sa.text("SELECT test_spec FROM test_result WHERE id = :id"), {"id": seeded["result"]}
        ).scalar()
        assert spec == {
            "turns": [{"input": "Hi", "expect": {"response": "Hello"}}],
            "expect": {"contract": {"criteria": ["polite"]}},
            "metrics": [],
        }

    def test_the_jsonb_columns_go_and_the_view_keeps_its_grants(self, conn, seeded):
        role = f"one_store_reader_{uuid.uuid4().hex[:8]}"
        conn.execute(sa.text(f"CREATE ROLE {role}"))
        conn.execute(sa.text(f"GRANT SELECT ON v_test_result_stats TO {role}"))

        _migration.upgrade()

        assert "test_metrics" not in _columns(conn, "test_result")
        assert "trace_metrics" not in _columns(conn, "trace")
        assert "test_metrics" not in _columns(conn, "v_test_result_stats")
        grantees = conn.execute(
            sa.text(
                "SELECT grantee FROM information_schema.role_table_grants"
                " WHERE table_name = 'v_test_result_stats' AND privilege_type = 'SELECT'"
            )
        ).scalars()
        assert role in set(grantees)

    def test_downgrade_numbers_same_named_metrics(self, conn, seeded):
        _migration.upgrade()
        # A second metric of the same name on the result, which the new key allows.
        params = {"id": seeded["result"], "other": str(uuid.uuid4())}
        for statement in (
            "CREATE TEMP TABLE twin AS SELECT * FROM metric_result WHERE test_result_id = :id",
            "UPDATE twin SET id = gen_random_uuid(), metric_id = CAST(:other AS uuid),"
            " is_successful = false",
            "INSERT INTO metric_result SELECT * FROM twin",
        ):
            conn.execute(sa.text(statement), params)

        _migration.downgrade()

        metrics = conn.execute(
            sa.text("SELECT test_metrics -> 'metrics' FROM test_result WHERE id = :id"),
            {"id": seeded["result"]},
        ).scalar()
        assert set(metrics) == {"Refunds", "Refunds (2)"}
        assert {metrics[k]["is_successful"] for k in metrics} == {True, False}
        assert all(len(metrics[k]["spans"]) == 1 for k in metrics)
