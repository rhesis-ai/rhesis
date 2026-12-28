"""d072a99a1844 stores tests and results as messages.

Old shapes are written straight into the head columns, which the walk converts wherever it
finds them. Runs on ``admin_test_db``; everything rolls back at teardown.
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

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "tests_as_messages_d072a99a1844", _VERSIONS / "d072a99a1844_tests_as_messages.py"
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)

TURNS = [
    {"input": "Hi", "reply": "Hello"},
    {"input": "Refund?", "expect": {"response": "Within 30 days", "tool_calls": [{"name": "r"}]}},
]
MESSAGES = [
    {"role": "user", "content": "Hi"},
    {"role": "assistant", "content": "Hello"},
    {"role": "user", "content": "Refund?"},
]
REPLIES = [{}, {"response": "Within 30 days", "tool_calls": [{"name": "r"}]}]
CONTRACT = {"assertions": ["Refuses"], "fingerprint": "f"}


@pytest.fixture
def db(admin_test_db, test_org_id, authenticated_user_id):
    ids = {"org": test_org_id, "user": authenticated_user_id}

    def insert(table: str, **values):
        columns = ", ".join(["organization_id", "user_id", *values])
        params = ", ".join(
            ["CAST(:org AS uuid)", "CAST(:user AS uuid)"]
            + [
                f"CAST(:{k} AS jsonb)" if isinstance(v, (dict, list)) else f":{k}"
                for k, v in values.items()
            ]
        )
        bound = {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in values.items()}
        return admin_test_db.execute(
            sa.text(f"INSERT INTO {table} ({columns}) VALUES ({params}) RETURNING id"),
            {**ids, **bound},
        ).scalar_one()

    return admin_test_db, insert


def _row(db, table: str, row_id, columns: str):
    return (
        db.execute(sa.text(f"SELECT {columns} FROM {table} WHERE id = :id"), {"id": row_id})
        .mappings()
        .one()
    )


@pytest.mark.integration
def test_tests_become_messages_and_written_tests_lose_their_goal(db):
    session, insert = db
    written = insert(
        "test",
        messages=TURNS,
        goal="Get a refund",
        restrictions="No promises",
        expect={"goal": "stale", "contract": CONTRACT},
        metrics=[{"name": "Own", "class_name": "NumericJudge", "target": {"on": "turn"}}],
    )
    simulated = insert(
        "test",
        messages=[],
        simulate=True,
        goal="Book a room",
        restrictions="Never overbook",
        expect={"contract": CONTRACT, "tool_calls": [{"name": "book"}]},
    )
    # What a metric judges keeps its name.
    metric = insert(
        "metric",
        name=f"Tuned {uuid.uuid4()}",
        evaluation_prompt="Judge it",
        score_type="binary",
        config={"target": {"on": "conversation"}},
    )
    tuning = insert(
        "test", messages=[{"input": "Hi", "reply": "Hey"}], goal="Greet", metric_id=metric
    )

    counts = _migration.migrate(session.connection(), page_size=2)

    assert counts["test"] >= 3
    columns = "messages, expect, contract, goal, restrictions, metrics"
    assert dict(_row(session, "test", written, columns)) == {
        "messages": MESSAGES,
        "expect": {"replies": REPLIES},
        "contract": None,
        "goal": None,
        "restrictions": None,
        "metrics": [{"name": "Own", "class_name": "NumericJudge", "target": {"on": "turn"}}],
    }
    assert dict(_row(session, "test", simulated, columns)) == {
        "messages": [],
        "expect": {"tool_calls": [{"name": "book"}]},
        "contract": CONTRACT,
        "goal": "Book a room",
        "restrictions": "Never overbook",
        "metrics": [],
    }
    # A tuning case keeps what its metric is shown.
    assert _row(session, "test", tuning, "messages, goal") == {
        "messages": [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hey"}],
        "goal": "Greet",
    }
    assert _row(session, "metric", metric, "config")["config"] == {"target": {"on": "conversation"}}
    assert _migration.migrate(session.connection())["test"] == 0


@pytest.mark.integration
def test_the_downgrade_writes_turns_back(db):
    session, insert = db
    written = insert("test", messages=TURNS, expect={})

    _migration.migrate(session.connection())
    _migration.revert(session.connection())

    stored = _row(session, "test", written, "messages, expect")
    assert stored["messages"] == [
        {"input": "Hi", "reply": "Hello"},
        {"input": "Refund?", "expect": REPLIES[1]},
    ]
    assert stored["expect"] == {}


@pytest.mark.integration
def test_results_become_messages_and_turn_annotations_stay(db, test_org_id):
    session, insert = db
    output = {
        "turns": [{"index": 0, "source": "script", "input": "Hi", "reply": "Hello"}],
        "stop_reason": "max_turns",
        "error": {"kind": "endpoint", "message": "x", "turn_index": 0},
    }
    result = insert("test_result", test_output=output, test_spec={"turns": [{"input": "Hi"}]})
    status = session.execute(
        sa.text("SELECT id FROM status WHERE organization_id = :org LIMIT 1"),
        {"org": test_org_id},
    ).scalar_one()
    annotation = insert(
        "annotation",
        status_id=status,
        entity_type="TestResult",
        entity_id=result,
        target_type="turn",
        target_reference="Turn 1",
    )

    _migration.migrate(session.connection())

    stored = _row(session, "test_result", result, "test_output, test_spec")
    assert stored["test_output"]["messages"] == [
        {"role": "user", "place": 0, "source": "script", "content": "Hi"},
        {"role": "assistant", "place": 0, "source": "script", "content": "Hello"},
    ]
    assert stored["test_output"]["stop_reason"] == "max_messages"
    assert stored["test_output"]["error"] == {"kind": "endpoint", "message": "x", "place": 0}
    assert stored["test_spec"]["messages"] == [{"role": "user", "content": "Hi"}]
    assert dict(_row(session, "annotation", annotation, "target_type, target_reference")) == {
        "target_type": "turn",
        "target_reference": "Turn 1",
    }


@pytest.mark.integration
def test_the_schema_steps_back_and_forward(admin_test_db):
    conn = admin_test_db.connection()

    def columns(table):
        return set(
            conn.execute(
                sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
                {"t": table},
            ).scalars()
        )

    with Operations.context(MigrationContext.configure(conn)):
        _migration.schema_downgrade(conn)
        assert {"turns", "min_turns", "max_turns"} <= columns("test")
        assert "contract" not in columns("test")
        assert {"simulate", "sent_turns"} <= columns("v_test_result_stats")

        _migration.schema_upgrade(conn)

    assert {"messages", "min_messages", "max_messages", "contract"} <= columns("test")
    for view in ("v_test_result_stats", "v_metric_stats", "v_test_stats"):
        assert {"has_simulation", "sent_messages"} <= columns(view)
