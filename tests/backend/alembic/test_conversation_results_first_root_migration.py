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
from rhesis.backend.app.constants import AnnotationTarget, EntityType
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.scope import bypass_tenant_filter
from rhesis.backend.app.utils.crud_utils import get_or_create_status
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
PASSED_CONVERSATION = {"conversation_metrics": {"metrics": {"Goal": {"is_successful": True}}}}
TURN = {"turn_metrics": {"metrics": {"Fast": {"is_successful": True}}}}

NOT_EVALUATED = (None, Execution.NOT_RUN.value, None)


@pytest.fixture
def migration_ops(test_db):
    # alembic/env.py runs migrations under this bypass too.
    with (
        Operations.context(MigrationContext.configure(test_db.connection())),
        bypass_tenant_filter(),
    ):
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


def _insert_org(conn):
    org = str(uuid.uuid4())
    conn.execute(
        sa.text("INSERT INTO organization (id, name) VALUES (CAST(:o AS uuid), :n)"),
        {"o": org, "n": f"o-{org}"},
    )
    return org


def _insert_project(conn, org):
    project = str(uuid.uuid4())
    conn.execute(
        sa.text(
            "INSERT INTO project (id, name, organization_id) "
            "VALUES (CAST(:p AS uuid), :n, CAST(:o AS uuid))"
        ),
        {"p": project, "n": f"p-{project}", "o": org},
    )
    return project


def _raw_metrics(conn, *span_rows):
    """Each span's ``trace_metrics``, read on a connection that bypasses RLS."""
    rows = conn.execute(
        sa.text("SELECT id, trace_metrics FROM trace WHERE id = ANY(:ids)"),
        {"ids": list(span_rows)},
    )
    by_id = dict(rows.all())
    return [by_id[row] for row in span_rows]


def _status_id(test_db, org_id, name):
    return str(
        get_or_create_status(test_db, name, EntityType.TEST_RESULT, organization_id=org_id).id
    )


def _set_outcome(conn, span_row, status_id, verdict):
    conn.execute(
        sa.text(
            """
            UPDATE trace SET trace_metrics_status_id = CAST(:status_id AS uuid),
                execution = :execution, verdict = :verdict
            WHERE id = :id
            """
        ),
        {
            "id": span_row,
            "status_id": status_id,
            "execution": Execution.OK.value,
            "verdict": verdict.value,
        },
    )


def _outcomes(test_db, project_id, *span_rows):
    """Each span's (status id, execution, verdict)."""
    scope_to_org(test_db, test_db.info[TEST_GUC_KEY]["org_id"])
    scope_to_project(test_db, project_id)
    rows = test_db.connection().execute(
        sa.text(
            """
            SELECT id, CAST(trace_metrics_status_id AS text), execution, verdict
            FROM trace WHERE id = ANY(:ids)
            """
        ),
        {"ids": list(span_rows)},
    )
    by_id = {row[0]: tuple(row[1:]) for row in rows}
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
        # The child started before the later root, but a root is the donor.
        child = _span(
            conn, test_org_id, project_id, trace_id, "a" * 16, 1, {"x": 1, **CONVERSATION}
        )
        later = _span(conn, test_org_id, project_id, trace_id, None, 10, PASSED_CONVERSATION)

        migration.upgrade()

        assert _metrics(test_db, project_id, first, child, later) == [
            {**TURN, **PASSED_CONVERSATION},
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
class TestVerdicts:
    def test_a_first_root_that_takes_the_result_takes_its_verdict(
        self, test_db, migration_ops, test_org_id, project_id
    ):
        passed = _status_id(test_db, test_org_id, "Pass")
        failed = _status_id(test_db, test_org_id, "Fail")
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        trace_id = uuid.uuid4().hex
        # Its own turn passed; the failed conversation landed only on the later root.
        first = _span(conn, test_org_id, project_id, trace_id, None, 0, TURN)
        _set_outcome(conn, first, passed, Verdict.PASS)
        later = _span(conn, test_org_id, project_id, trace_id, None, 10, CONVERSATION)
        _set_outcome(conn, later, failed, Verdict.FAIL)

        migration.upgrade()

        assert _outcomes(test_db, project_id, first, later) == [
            (failed, Execution.OK.value, Verdict.FAIL.value),
            NOT_EVALUATED,
        ]

    def test_later_spans_lose_the_verdict_their_copy_gave_them(
        self, test_db, migration_ops, test_org_id, project_id
    ):
        passed = _status_id(test_db, test_org_id, "Pass")
        failed = _status_id(test_db, test_org_id, "Fail")
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        spans = _conversation(conn, test_org_id, project_id)
        for span_row in spans:
            _set_outcome(conn, span_row, failed, Verdict.FAIL)

        migration.upgrade()

        first, child, later, later_child = _outcomes(test_db, project_id, *spans)
        assert first == (failed, Execution.OK.value, Verdict.FAIL.value)
        # The later turn passed on its own.
        assert later == (passed, Execution.OK.value, Verdict.PASS.value)
        assert child == later_child == NOT_EVALUATED

    def test_a_reviewers_verdict_on_the_trace_stays(
        self, test_db, migration_ops, test_org_id, project_id, authenticated_user_id
    ):
        failed = _status_id(test_db, test_org_id, "Fail")
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        first, _, later, _ = _conversation(conn, test_org_id, project_id)
        _set_outcome(conn, later, failed, Verdict.FAIL)
        test_db.add(
            models.Annotation(
                entity_type=EntityType.TRACE.value,
                entity_id=later,
                target_type=AnnotationTarget.TRACE.value,
                status_id=failed,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                project_id=project_id,
            )
        )
        test_db.flush()

        migration.upgrade()

        assert _outcomes(test_db, project_id, later) == [
            (failed, Execution.OK.value, Verdict.FAIL.value)
        ]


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

    def test_a_scope_changes_only_its_own_rows(self, admin_test_db):
        """As a role that bypasses RLS, as a deploy's migration role may, only the
        statements' own org and project filters keep other scopes' rows out."""
        conn = admin_test_db.connection()
        org, other_org = _insert_org(conn), _insert_org(conn)
        project, other_project = _insert_project(conn, org), _insert_project(conn, org)
        theirs = _conversation(conn, org, other_project)
        trace_id = conn.execute(
            sa.text("SELECT trace_id FROM trace WHERE id = :id"), {"id": theirs[0]}
        ).scalar()
        # The same trace id in another org, filed under this project's id.
        other_org_copy = _span(conn, other_org, project, trace_id, "c" * 16, -200, CONVERSATION)
        # The same trace id in this project, with its own first root and a copy.
        first = _span(conn, org, project, trace_id, None, -100, CONVERSATION)
        copy = _span(conn, org, project, trace_id, "a" * 16, -99, CONVERSATION)

        dropped = migration.clear_scope(conn, org, project)

        assert dropped == 1
        assert _raw_metrics(conn, first, copy, other_org_copy, *theirs) == [
            CONVERSATION,
            None,
            CONVERSATION,
            {**TURN, **CONVERSATION},
            CONVERSATION,
            {**TURN, **CONVERSATION},
            CONVERSATION,
        ]
