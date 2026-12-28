"""c3f7a9e15d82: stored results that errored get the flag, and v_metric_stats shows it.

Runs inside the ``admin_test_db`` transaction, so every DDL rolls back at teardown.
"""

import importlib.util
import os
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from rhesis.backend.alembic.utils.metric_result_backfill import backfill
from tests.backend.alembic.test_backfill_metric_result import _insert_result, _insert_span
from tests.backend.alembic.test_metric_stats_from_metric_result_migration import _insert, _snapshot

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions/c3f7a9e15d82_metric_result_errored.py"
)
_spec = importlib.util.spec_from_file_location("mig_c3f7a9e15d82", _PATH)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)

FAILED = {"is_successful": False, "score": 0.0}
ENTRIES = {
    "Errored": {**FAILED, "error": "timed out", "spans": [FAILED]},
    "Reviewed": {
        "is_successful": True,
        "score": 0.0,
        "override": {"original_value": False, "original_error": "timed out"},
    },
    "Empty error": {**FAILED, "error": ""},
    "Failed": FAILED,
    "No verdict": {"is_successful": None, "score": 0.5},
    "Not applicable": {"is_successful": None, "not_applicable": True},
    "Both": {"is_successful": None, "not_applicable": True, "error": "timed out"},
}
CLEAN = {name: FAILED for name in ENTRIES}
ERRORED = {"Errored", "Reviewed", "Both"}


@pytest.fixture
def conn(admin_test_db, monkeypatch):
    # The tests roll back at the end, so nothing may commit as the migration does.
    monkeypatch.setattr(MigrationContext, "autocommit_block", nullcontext)
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        yield connection


@pytest.fixture
def project_id(conn, test_org_id, authenticated_user_id):
    return _insert(
        conn,
        "project",
        name=f"Errored {uuid.uuid4().hex[:8]}",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )


def _errored(conn, project_id) -> set:
    """(source, a conversation?, metric) of every flagged row, which must be combined ones."""
    rows = conn.execute(
        sa.text(
            "SELECT source, source = 'trace' AND subject_span_id IS NULL, metric_name, level"
            " FROM metric_result WHERE project_id = :project AND errored"
        ),
        {"project": project_id},
    ).fetchall()
    assert all(row[3] == "metric" for row in rows)
    return {tuple(row[:3]) for row in rows}


def _store(conn, org_id, user_id, project_id) -> set:
    """A test result, a turn, and a conversation whose later copy is clean."""
    _insert_result(conn, org_id, user_id, project_id, {"metrics": ENTRIES})
    turn = {"turn_metrics": {"metrics": ENTRIES}}
    _insert_span(conn, org_id, project_id, "a" * 32, "1" * 16, None, 0, turn)
    for offset, metrics in enumerate((ENTRIES, CLEAN)):
        conversation = {"conversation_metrics": {"metrics": metrics}}
        span_id = str(offset + 2) * 16
        _insert_span(conn, org_id, project_id, "b" * 32, span_id, None, offset, conversation)
    subjects = (("test", False), ("trace", False), ("trace", True))
    return {(*subject, name) for subject in subjects for name in ERRORED}


@pytest.mark.parametrize("batch_size", [1, 1000])
def test_stored_errors_are_flagged_and_nothing_else(
    conn, test_org_id, authenticated_user_id, project_id, monkeypatch, batch_size
):
    monkeypatch.setattr(_migration, "_BATCH_SIZE", batch_size)
    _migration.downgrade()
    expected = _store(conn, test_org_id, authenticated_user_id, project_id)
    backfill(conn)

    _migration.upgrade()

    assert _errored(conn, project_id) == expected


def test_errors_once_stored_as_failures_lose_the_verdict_and_the_score(
    conn, test_org_id, authenticated_user_id, project_id
):
    _migration.downgrade()
    _store(conn, test_org_id, authenticated_user_id, project_id)
    backfill(conn)
    conn.execute(
        sa.text(
            "UPDATE metric_result SET automated_success = false, score = 0.0,"
            " is_successful = has_override"
            " WHERE project_id = :project AND level = 'metric' AND metric_name = ANY(:names)"
        ),
        {"project": project_id, "names": list(ERRORED)},
    )

    _migration.upgrade()

    rows = conn.execute(
        sa.text(
            "SELECT metric_name, is_successful, automated_success, score FROM metric_result"
            " WHERE project_id = :project AND source = 'test' AND level = 'metric'"
        ),
        {"project": project_id},
    )
    assert {row[0]: tuple(row[1:]) for row in rows} == {
        "Errored": (None, None, None),
        "Reviewed": (True, None, None),
        "Empty error": (False, False, 0.0),
        "Failed": (False, False, 0.0),
        "No verdict": (None, None, 0.5),
        "Not applicable": (None, None, None),
        "Both": (None, None, None),
    }


def test_the_backfill_writes_the_flag_once_the_column_exists(
    conn, test_org_id, authenticated_user_id, project_id
):
    expected = _store(conn, test_org_id, authenticated_user_id, project_id)

    backfill(conn)

    assert _errored(conn, project_id) == expected


def test_round_trip_keeps_the_view_and_its_grants(conn):
    conn.execute(sa.text("GRANT SELECT ON v_metric_stats TO PUBLIC"))
    before = _snapshot(conn, "v_metric_stats")

    _migration.downgrade()
    assert "errored" not in _snapshot(conn, "v_metric_stats")["v_metric_stats"][0]
    _migration.upgrade()

    after = _snapshot(conn, "v_metric_stats")
    assert after["v_metric_stats"][:2] == before["v_metric_stats"][:2]
    assert "=r/" in after["v_metric_stats"][2]


def test_an_error_the_judge_caught_is_flagged_by_its_reason(
    conn, test_org_id, authenticated_user_id, project_id
):
    """Its entry has no ``error``: only the reason the judge wrote tells it from a fail."""
    caught = {**FAILED, "reason": "Error evaluating with Helpful: rate limited"}
    entries = {
        "Caught": caught,
        "Reviewed as pass": {
            **caught,
            "is_successful": True,
            "override": {"original_value": False},
        },
        "Quotes it": {**FAILED, "reason": "The reply says: Error evaluating with Helpful"},
        "Passed": {**caught, "is_successful": True},
    }
    _migration.downgrade()
    _insert_result(conn, test_org_id, authenticated_user_id, project_id, {"metrics": entries})
    backfill(conn)

    _migration.upgrade()

    rows = conn.execute(
        sa.text(
            "SELECT metric_name, errored, is_successful, automated_success, score"
            " FROM metric_result WHERE project_id = :project"
        ),
        {"project": project_id},
    )
    assert {row[0]: tuple(row[1:]) for row in rows} == {
        "Caught": (True, None, None, None),
        "Reviewed as pass": (True, True, None, None),
        "Quotes it": (False, False, False, 0.0),
        "Passed": (False, True, True, 0.0),
    }


def test_a_reviewer_who_agreed_with_the_fail_keeps_their_verdict(
    conn, test_org_id, authenticated_user_id, project_id
):
    """Agreeing with the stored fail was not kept as an override; only the annotation says so."""
    errored = {**FAILED, "error": "timed out"}
    entries = {"Tool Accuracy": errored, "Other": errored, "Withdrawn": errored}
    _migration.downgrade()
    result_id = _insert_result(
        conn, test_org_id, authenticated_user_id, project_id, {"metrics": entries}
    )
    backfill(conn)
    conn.execute(
        sa.text(
            "UPDATE metric_result SET is_successful = false, automated_success = false"
            " WHERE test_result_id = :id"
        ),
        {"id": result_id},
    )
    status_id = _insert(conn, "status", name="Fail", organization_id=test_org_id)
    for reference, withdrawn in (("tool-accuracy", False), ("Withdrawn", True)):
        annotation_id = _insert(
            conn,
            "annotation",
            organization_id=test_org_id,
            project_id=project_id,
            user_id=authenticated_user_id,
            entity_type="TestResult",
            entity_id=result_id,
            target_type="metric",
            target_reference=reference,
            status_id=status_id,
        )
        if withdrawn:
            conn.execute(
                sa.text("UPDATE annotation SET deleted_at = now() WHERE id = :id"),
                {"id": annotation_id},
            )

    _migration.upgrade()

    rows = conn.execute(
        sa.text(
            "SELECT metric_name, errored, is_successful FROM metric_result"
            " WHERE test_result_id = :id"
        ),
        {"id": result_id},
    )
    assert {row[0]: tuple(row[1:]) for row in rows} == {
        "Tool Accuracy": (True, False),
        "Other": (True, None),
        "Withdrawn": (True, None),
    }


def test_a_rerun_after_a_failure_finishes_the_job(
    conn, test_org_id, authenticated_user_id, project_id
):
    expected = _store(conn, test_org_id, authenticated_user_id, project_id)
    backfill(conn)
    conn.execute(sa.text("UPDATE metric_result SET errored = false"))

    _migration.upgrade()
    assert _errored(conn, project_id) == expected
    _migration.upgrade()

    assert _errored(conn, project_id) == expected
    assert conn.execute(
        sa.text("SELECT current_setting('app.current_project', true)")
    ).scalar() in ("", None)


def test_every_step_commits_on_its_own(monkeypatch):
    """One transaction for all of them deadlocks with anyone reading the view."""
    events = []

    class Context:
        @contextmanager
        def autocommit_block(self):
            events.append("autocommit")
            yield
            events.append("done")

    fake_op = SimpleNamespace(
        get_bind=lambda: MagicMock(),
        get_context=Context,
        add_column=lambda _table, column: events.append(f"add {column.name}"),
        execute=lambda _sql: events.append("view"),
    )
    monkeypatch.setattr(_migration, "op", fake_op)
    monkeypatch.setattr(_migration, "column_exists", lambda *_: False)
    monkeypatch.setattr(_migration, "_flag_errored", lambda _conn: events.append("flag"))

    _migration.upgrade()

    assert events == ["autocommit", "add errored", "view", "flag", "done"]
