"""545f3c10c50a: conversation result rows hang off each trace's first root span."""

import importlib.util
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from rhesis.backend.app.constants import MetricResultLevel, MetricResultSource
from tests.backend.alembic.test_conversation_results_first_root_migration import (
    _insert_org,
    _insert_project,
    _project,
    _span,
)
from tests.backend.fixtures.rls import TEST_GUC_KEY, scope_to_org, scope_to_project

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "reanchor_545f3c10c50a", _VERSIONS / "545f3c10c50a_reanchor_conversation_results.py"
)
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)

METRIC, UNIT = MetricResultLevel.METRIC.value, MetricResultLevel.UNIT.value


@pytest.fixture
def migration_ops(test_db):
    with Operations.context(MigrationContext.configure(test_db.connection())):
        yield


@pytest.fixture
def project_id(test_db, test_org_id, authenticated_user_id):
    return _project(test_db, test_org_id, authenticated_user_id)


def _span_id(conn, span_row):
    return conn.execute(
        sa.text("SELECT span_id FROM trace WHERE id = :id"), {"id": span_row}
    ).scalar()


def _trace_id(conn, span_row):
    return conn.execute(
        sa.text("SELECT trace_id FROM trace WHERE id = :id"), {"id": span_row}
    ).scalar()


def _result(conn, org_id, project_id, trace_id, anchor, level=METRIC, **columns):
    """A production result row; conversation-level unless ``subject_span_id`` is given."""
    values = {
        "org": org_id,
        "project": project_id,
        "source": MetricResultSource.TRACE.value,
        "level": level,
        "name": f"m-{uuid.uuid4().hex[:6]}",
        "trace_id": trace_id,
        "anchor": anchor,
        "subject_span_id": columns.get("subject_span_id"),
        "unit_span_id": columns.get("unit_span_id"),
        "unit_index": 0 if level == UNIT else None,
        "occurred_at": datetime(2026, 11, 1, tzinfo=timezone.utc),
    }
    return conn.execute(
        sa.text(
            """
            INSERT INTO metric_result (
                organization_id, project_id, source, level, metric_name, trace_id,
                span_row_id, subject_span_id, unit_span_id, unit_index, occurred_at
            )
            VALUES (
                CAST(:org AS uuid), CAST(:project AS uuid), :source, :level, :name, :trace_id,
                :anchor, :subject_span_id, :unit_span_id, :unit_index, :occurred_at
            )
            RETURNING id
            """
        ),
        values,
    ).scalar()


def _anchors(conn, *rows):
    found = dict(
        conn.execute(
            sa.text("SELECT id, span_row_id FROM metric_result WHERE id = ANY(:ids)"),
            {"ids": list(rows)},
        ).all()
    )
    return [found[row] for row in rows]


def _scoped_anchors(test_db, project_id, *rows):
    scope_to_org(test_db, test_db.info[TEST_GUC_KEY]["org_id"])
    scope_to_project(test_db, project_id)
    return _anchors(test_db.connection(), *rows)


def _conversation(conn, org_id, project_id):
    """A first root and a later turn's root with a child, and the backfill's rows anchored on
    the later root: (first, later, child, rows by name)."""
    trace_id = uuid.uuid4().hex
    first = _span(conn, org_id, project_id, trace_id, None, 0)
    later = _span(conn, org_id, project_id, trace_id, None, 10)
    child = _span(conn, org_id, project_id, trace_id, _span_id(conn, later), 11)
    rows = {
        "metric": _result(conn, org_id, project_id, trace_id, later),
        # A unit whose span wasn't stored hung off the anchor.
        "fallback_unit": _result(
            conn, org_id, project_id, trace_id, later, UNIT, unit_span_id="f" * 16
        ),
        "unanchored_unit": _result(conn, org_id, project_id, trace_id, None, UNIT),
        # A unit on the span it judged.
        "judged_unit": _result(
            conn, org_id, project_id, trace_id, child, UNIT, unit_span_id=_span_id(conn, child)
        ),
        # A turn unit judging the later root itself.
        "turn_unit": _result(
            conn, org_id, project_id, trace_id, later, UNIT, unit_span_id=_span_id(conn, later)
        ),
        # The later turn's own result.
        "turn_result": _result(
            conn,
            org_id,
            project_id,
            trace_id,
            later,
            subject_span_id=_span_id(conn, later),
        ),
    }
    return first, later, child, rows


@pytest.mark.integration
class TestReanchor:
    def test_conversation_rows_move_to_the_first_root(
        self, test_db, migration_ops, test_org_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        first, later, child, rows = _conversation(conn, test_org_id, project_id)

        migration.upgrade()

        assert _scoped_anchors(test_db, project_id, *rows.values()) == [
            first,
            first,
            first,
            child,
            later,
            later,
        ]

    def test_a_rerun_moves_nothing(self, test_db, migration_ops, test_org_id, project_id):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        _, _, _, rows = _conversation(conn, test_org_id, project_id)
        migration.upgrade()
        after_first = _scoped_anchors(test_db, project_id, *rows.values())

        assert migration.reanchor_scope(test_db.connection(), test_org_id, project_id) == 0
        assert _scoped_anchors(test_db, project_id, *rows.values()) == after_first

    def test_a_trace_without_a_root_is_left_alone(
        self, test_db, migration_ops, test_org_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        trace_id = uuid.uuid4().hex
        orphan = _span(conn, test_org_id, project_id, trace_id, "c" * 16, 0)
        row = _result(conn, test_org_id, project_id, trace_id, orphan)

        migration.upgrade()

        assert _scoped_anchors(test_db, project_id, row) == [orphan]

    def test_an_empty_trace_id_is_left_alone(self, test_db, migration_ops, test_org_id, project_id):
        """The first page's cursor is "", so an empty id would sort with it: it is left out
        rather than skipped or read again."""
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        first, later, _, rows = _conversation(conn, test_org_id, project_id)
        empty = _result(conn, test_org_id, project_id, "", later)

        moved = migration.reanchor_scope(conn, test_org_id, project_id, batch_size=1)

        assert moved == 3
        assert _scoped_anchors(test_db, project_id, empty, rows["metric"]) == [later, first]

    def test_every_project_is_reached_under_rls(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        other = _project(test_db, test_org_id, authenticated_user_id)
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        mine_first, _, _, mine = _conversation(conn, test_org_id, project_id)
        scope_to_project(test_db, other)
        theirs_first, _, _, theirs = _conversation(conn, test_org_id, other)

        migration.upgrade()

        assert _scoped_anchors(test_db, project_id, mine["metric"]) == [mine_first]
        assert _scoped_anchors(test_db, other, theirs["metric"]) == [theirs_first]

    def test_a_scope_changes_only_its_own_rows(self, admin_test_db):
        """As a role that bypasses RLS, only the statements' own filters keep other scopes'
        rows out."""
        conn = admin_test_db.connection()
        org = _insert_org(conn)
        project, other_project = _insert_project(conn, org), _insert_project(conn, org)
        _, later, _, theirs = _conversation(conn, org, other_project)
        trace_id = _trace_id(conn, later)
        # The same trace id in this project, with its own first root.
        first = _span(conn, org, project, trace_id, None, -100)
        own_later = _span(conn, org, project, trace_id, None, -50)
        mine = _result(conn, org, project, trace_id, own_later)

        moved = migration.reanchor_scope(conn, org, project)

        assert moved == 1
        assert _anchors(conn, mine, theirs["metric"]) == [first, later]
