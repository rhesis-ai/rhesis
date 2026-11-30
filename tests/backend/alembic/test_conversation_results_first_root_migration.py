"""a496337971e6: conversation results stay on each trace's first root span only."""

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

from rhesis.backend.app import models
from tests.backend.fixtures.rls import TEST_GUC_KEY, scope_to_org, scope_to_project

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "first_root_a496337971e6", _VERSIONS / "a496337971e6_conversation_results_on_first_root.py"
)
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)

CONVERSATION = {"conversation_metrics": {"metrics": {"Goal": {"is_successful": False}}}}
TURN = {"turn_metrics": {"metrics": {"Fast": {"is_successful": True}}}}


@pytest.fixture
def migration_ops(test_db):
    with Operations.context(MigrationContext.configure(test_db.connection())):
        yield


def _project(test_db, org_id, user_id):
    project = models.Project(
        name=f"First root {uuid.uuid4().hex[:8]}", organization_id=org_id, user_id=user_id
    )
    test_db.add(project)
    test_db.flush()
    return str(project.id)


@pytest.fixture
def project_id(test_db, test_org_id, authenticated_user_id):
    return _project(test_db, test_org_id, authenticated_user_id)


def _span(conn, org_id, project_id, trace_id, parent, offset, metrics=None):
    """A span with raw ``trace_metrics`` JSON (any JSON, to try bad data)."""
    start = datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(seconds=offset)
    return conn.execute(
        sa.text(
            """
            INSERT INTO trace (
                trace_id, span_id, parent_span_id, project_id, organization_id, environment,
                span_name, span_kind, start_time, end_time, duration_ms, status_code,
                attributes, events, links, resource, trace_metrics
            )
            VALUES (
                :trace_id, :span_id, :parent, CAST(:project AS uuid), CAST(:org AS uuid),
                'production', 'function.chat', 'INTERNAL', :start, :end, 1.0, 'OK',
                '{}', '[]', '[]', '{}', CAST(:metrics AS jsonb)
            )
            RETURNING id
            """
        ),
        {
            "trace_id": trace_id,
            "span_id": uuid.uuid4().hex[:16],
            "parent": parent,
            "project": project_id,
            "org": org_id,
            "start": start,
            "end": start + timedelta(milliseconds=1),
            "metrics": json.dumps(metrics) if metrics is not None else None,
        },
    ).scalar()


def _metrics(test_db, project_id, *span_rows):
    scope_to_org(test_db, test_db.info[TEST_GUC_KEY]["org_id"])
    scope_to_project(test_db, project_id)
    rows = test_db.connection().execute(
        sa.text("SELECT id, trace_metrics FROM trace WHERE id = ANY(:ids)"),
        {"ids": list(span_rows)},
    )
    by_id = dict(rows.all())
    return [by_id[row] for row in span_rows]


def _conversation(conn, org_id, project_id):
    """A first root, its child, and a later turn's root and child, all holding the copy."""
    trace_id = uuid.uuid4().hex
    first = _span(conn, org_id, project_id, trace_id, None, 0, {**TURN, **CONVERSATION})
    child = _span(conn, org_id, project_id, trace_id, "a" * 16, 1, CONVERSATION)
    later = _span(conn, org_id, project_id, trace_id, None, 10, {**TURN, **CONVERSATION})
    later_child = _span(conn, org_id, project_id, trace_id, "b" * 16, 11, CONVERSATION)
    return first, child, later, later_child


@pytest.mark.integration
class TestConversationResultsOnFirstRoot:
    def test_copies_are_cleared_and_the_first_roots_kept(
        self, test_db, migration_ops, test_org_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        spans = _conversation(conn, test_org_id, project_id)

        migration.upgrade()

        assert _metrics(test_db, project_id, *spans) == [
            {**TURN, **CONVERSATION},
            None,
            TURN,
            None,
        ]

    def test_a_first_root_without_the_result_takes_it_from_the_earliest_root(
        self, test_db, migration_ops, test_org_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        trace_id = uuid.uuid4().hex
        # Stored after the last conversation evaluation, though it started first.
        first = _span(conn, test_org_id, project_id, trace_id, None, 0, TURN)
        child = _span(
            conn, test_org_id, project_id, trace_id, "a" * 16, 1, {"x": 1, **CONVERSATION}
        )
        later = _span(conn, test_org_id, project_id, trace_id, None, 10, CONVERSATION)

        migration.upgrade()

        assert _metrics(test_db, project_id, first, child, later) == [
            {**TURN, **CONVERSATION},
            {"x": 1},
            None,
        ]

    def test_bad_data_is_left_alone(self, test_db, migration_ops, test_org_id, project_id):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        # A first root that can't hold the result: its copies stay rather than be lost.
        stuck = uuid.uuid4().hex
        odd_root = _span(conn, test_org_id, project_id, stuck, None, 0, ["conversation_metrics"])
        stuck_copy = _span(conn, test_org_id, project_id, stuck, "a" * 16, 1, CONVERSATION)
        # A trace with no root span has no first root to keep the result on.
        rootless = uuid.uuid4().hex
        orphan = _span(conn, test_org_id, project_id, rootless, "c" * 16, 0, CONVERSATION)
        # A JSON null and a string on spans of a normal trace.
        first, *_ = _conversation(conn, test_org_id, project_id)
        trace_id = conn.execute(
            sa.text("SELECT trace_id FROM trace WHERE id = :id"), {"id": first}
        ).scalar()
        null_json = _span(conn, test_org_id, project_id, trace_id, "d" * 16, 2, None)
        conn.execute(
            sa.text("UPDATE trace SET trace_metrics = 'null'::jsonb WHERE id = :id"),
            {"id": null_json},
        )
        text_json = _span(conn, test_org_id, project_id, trace_id, "d" * 16, 3, "conversation")

        migration.upgrade()

        assert _metrics(test_db, project_id, odd_root, stuck_copy, orphan) == [
            ["conversation_metrics"],
            CONVERSATION,
            CONVERSATION,
        ]
        assert _metrics(test_db, project_id, first, null_json, text_json) == [
            {**TURN, **CONVERSATION},
            None,
            "conversation",
        ]

    def test_a_null_first_root_takes_the_result(
        self, test_db, migration_ops, test_org_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        trace_id = uuid.uuid4().hex
        first = _span(conn, test_org_id, project_id, trace_id, None, 0, None)
        copy = _span(conn, test_org_id, project_id, trace_id, None, 5, CONVERSATION)

        migration.upgrade()

        assert _metrics(test_db, project_id, first, copy) == [CONVERSATION, None]

    def test_a_rerun_changes_nothing(self, test_db, migration_ops, test_org_id, project_id):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        spans = _conversation(conn, test_org_id, project_id)
        migration.upgrade()
        after_first = _metrics(test_db, project_id, *spans)

        scope_to_project(test_db, project_id)
        assert migration.clear_scope(conn, test_org_id, project_id) == 0
        migration.upgrade()

        assert _metrics(test_db, project_id, *spans) == after_first


@pytest.mark.integration
class TestTenantScopes:
    def test_every_project_is_reached_under_rls(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        """The test role has no BYPASSRLS, so a project the migration didn't bind would keep
        its copies."""
        other = _project(test_db, test_org_id, authenticated_user_id)
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        mine = _conversation(conn, test_org_id, project_id)
        scope_to_project(test_db, other)
        theirs = _conversation(conn, test_org_id, other)

        migration.upgrade()

        expected = [{**TURN, **CONVERSATION}, None, TURN, None]
        assert _metrics(test_db, project_id, *mine) == expected
        assert _metrics(test_db, other, *theirs) == expected

    def test_a_scope_changes_only_its_own_rows(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        other = _project(test_db, test_org_id, authenticated_user_id)
        conn = test_db.connection()
        scope_to_project(test_db, other)
        theirs = _conversation(conn, test_org_id, other)
        trace_id = conn.execute(
            sa.text("SELECT trace_id FROM trace WHERE id = :id"), {"id": theirs[0]}
        ).scalar()
        scope_to_project(test_db, project_id)
        # The same trace id in this project, with its own first root and a copy.
        first = _span(conn, test_org_id, project_id, trace_id, None, -100, CONVERSATION)
        copy = _span(conn, test_org_id, project_id, trace_id, "a" * 16, -99, CONVERSATION)

        dropped = migration.clear_scope(conn, test_org_id, project_id)

        assert dropped == 1
        assert _metrics(test_db, project_id, first, copy) == [CONVERSATION, None]
        assert _metrics(test_db, other, *theirs) == [
            {**TURN, **CONVERSATION},
            CONVERSATION,
            {**TURN, **CONVERSATION},
            CONVERSATION,
        ]
