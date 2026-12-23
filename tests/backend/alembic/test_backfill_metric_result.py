"""8cce560cced1: stored metric results become metric_result rows."""

import importlib.util
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricEntryKey
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.crud.test_run import get_unjudged_metrics_for_run
from rhesis.backend.app.outcomes import Execution, classify_metrics
from rhesis.backend.app.services.dev_run.summary import _metric_counts
from rhesis.backend.app.services.metric_results import Subject, build_rows
from rhesis.backend.app.services.report.metric_results import _verdicts
from tests.backend.fixtures.rls import TEST_GUC_KEY, scope_to_org, scope_to_project

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "backfill_8cce560cced1", _VERSIONS / "8cce560cced1_backfill_metric_result.py"
)
backfill = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backfill)

UNIT = {
    "span_id": "c" * 16,
    "name": "issue_refund",
    "score": 0.0,
    "is_successful": False,
    "reason": "too slow",
    "measured": 4200,
    "expected": 3000,
}
TEST_METRICS = {
    "metrics": {
        "Refunds": {
            "is_successful": True,
            "score": 0.0,
            "reason": "0 of 1 tool calls passed.",
            "target": "tool_call",
            "spans": [UNIT, {**UNIT, "span_id": "d" * 16, "turn": 4}],
            "override": {"original_value": False, "annotation_id": "a"},
        },
        "Tone": {"is_successful": None, "not_applicable": True, "reason": "nothing"},
        "Legacy": {"score": 1.0},
    }
}


@pytest.fixture
def migration_ops(test_db):
    with Operations.context(MigrationContext.configure(test_db.connection())):
        yield


@pytest.fixture
def project_id(test_db, test_org_id, authenticated_user_id):
    project = models.Project(
        name=f"Backfill {uuid.uuid4().hex[:8]}",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(project)
    test_db.flush()
    return str(project.id)


def _insert_result(conn, org_id, user_id, project_id, metrics):
    return conn.execute(
        sa.text(
            """
            INSERT INTO test_result (organization_id, user_id, project_id, test_metrics)
            VALUES (CAST(:org AS uuid), CAST(:user AS uuid), CAST(:project AS uuid),
                    CAST(:metrics AS jsonb))
            RETURNING id
            """
        ),
        {"org": org_id, "user": user_id, "project": project_id, "metrics": json.dumps(metrics)},
    ).scalar()


def _insert_span(conn, org_id, project_id, trace_id, span_id, parent, offset, metrics=None):
    start = datetime.now(timezone.utc) + timedelta(seconds=offset)
    return conn.execute(
        sa.text(
            """
            INSERT INTO trace (
                trace_id, span_id, parent_span_id, project_id, organization_id, environment,
                span_name, span_kind, span_type, start_time, end_time, duration_ms,
                status_code, attributes, events, links, resource, trace_metrics
            )
            VALUES (
                :trace_id, :span_id, :parent, CAST(:project AS uuid), CAST(:org AS uuid),
                'production', 'function.test', 'INTERNAL', 'tool.invoke', :start, :end, 1.0,
                'OK', '{}', '[]', '[]', '{}', CAST(:metrics AS jsonb)
            )
            RETURNING id
            """
        ),
        {
            "trace_id": trace_id,
            "span_id": span_id,
            "parent": parent,
            "project": project_id,
            "org": org_id,
            "start": start,
            "end": start + timedelta(milliseconds=1),
            "metrics": json.dumps(metrics) if metrics is not None else None,
        },
    ).scalar()


def _rows(test_db, project_id, **where):
    scope_to_org(test_db, test_db.info[TEST_GUC_KEY]["org_id"])
    scope_to_project(test_db, project_id)
    clauses = " AND ".join(f"{key} = :{key}" for key in where) or "true"
    return (
        test_db.connection()
        .execute(
            sa.text(f"SELECT * FROM metric_result WHERE {clauses}"),  # noqa: S608
            where,
        )
        .mappings()
        .all()
    )


@pytest.mark.integration
class TestBackfill:
    def test_test_results_become_metric_and_unit_rows(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        result_id = _insert_result(
            conn, test_org_id, authenticated_user_id, project_id, TEST_METRICS
        )
        trace_id = uuid.uuid4().hex
        span_row = _insert_span(conn, test_org_id, project_id, trace_id, "c" * 16, "e" * 16, 0)
        conn.execute(
            sa.text("UPDATE trace SET test_result_id = :r WHERE id = :s"),
            {"r": result_id, "s": span_row},
        )
        _insert_span(conn, test_org_id, project_id, trace_id, "e" * 16, None, -1)
        conn.execute(
            sa.text("UPDATE trace SET test_result_id = :r WHERE trace_id = :t"),
            {"r": result_id, "t": trace_id},
        )

        backfill.upgrade()

        rows = _rows(test_db, project_id, test_result_id=result_id)
        by = {(r["metric_name"], r["level"], r["unit_index"]): r for r in rows}
        assert set(by) == {
            ("Refunds", "metric", None),
            ("Refunds", "unit", 0),
            ("Refunds", "unit", 4),
            ("Tone", "metric", None),
        }
        metric = by[("Refunds", "metric", None)]
        assert (metric["is_successful"], metric["automated_success"], metric["has_override"]) == (
            True,
            False,
            True,
        )
        assert metric["trace_id"] == trace_id and metric["target"] == "tool_call"
        stored_unit = by[("Refunds", "unit", 0)]
        assert (stored_unit["span_row_id"], stored_unit["span_kind"]) == (span_row, "tool.invoke")
        assert (stored_unit["span_name"], stored_unit["measured"]) == ("issue_refund", 4200)
        assert stored_unit["expected"] == 3000
        assert by[("Refunds", "unit", 4)]["span_row_id"] is None
        tone = by[("Tone", "metric", None)]
        assert tone["not_applicable"] is True and tone["is_successful"] is None

    def test_every_path_reads_the_same_metrics_as_errored(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id, db_endpoint
    ):
        failed = {"is_successful": False, "score": 0.0}
        reviewed = {"original_value": False, "original_error": "rate limited"}
        # name: (entry, (is_successful, automated_success, has_override, score))
        cases = {
            "Errored": ({**failed, "error": "rate limited"}, (None, None, False, None)),
            "Label": ({**failed, "score": "error", "error": "x"}, (None, None, False, None)),
            "Reviewed pass": (
                {**failed, "is_successful": True, "override": reviewed},
                (True, None, True, None),
            ),
            "Reviewed fail": ({**failed, "override": reviewed}, (False, None, True, None)),
            "Failed": (failed, (False, False, False, 0.0)),
            "Overridden": (
                {**failed, "is_successful": True, "override": {"original_value": False}},
                (True, False, True, 0.0),
            ),
            **{
                f"No error {value!r}": ({**failed, "error": value}, (False, False, False, 0.0))
                for value in (None, "", False, 0, 0.0, [], {})
            },
            **{
                f"Error {value!r}": ({**failed, "error": value}, (None, None, False, None))
                for value in ("0", "false", "null", "[]", "{}", True, 1, [0], {"code": 429})
            },
        }
        metrics = {name: entry for name, (entry, _) in cases.items()}
        expected = {name: row for name, (_, row) in cases.items()}
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        result_id = _insert_result(
            conn, test_org_id, authenticated_user_id, project_id, {"metrics": metrics}
        )
        config = models.TestConfiguration(endpoint_id=db_endpoint.id, organization_id=test_org_id)
        run = models.TestRun(test_configuration=config, organization_id=test_org_id)
        test_db.add(run)
        test_db.flush()
        conn.execute(
            sa.text("UPDATE test_result SET test_run_id = :run WHERE id = :id"),
            {"run": run.id, "id": result_id},
        )

        backfill.upgrade()

        def read(rows):
            columns = ("is_successful", "automated_success", "has_override", "score")
            assert all(row["score_label"] is None for row in rows)
            return {row["metric_name"]: tuple(row[c] for c in columns) for row in rows}

        subject = Subject(
            key=SubjectKey.for_test_result(result_id),
            organization_id=test_org_id,
            project_id=project_id,
            occurred_at=datetime.now(timezone.utc),
        )
        assert read(_rows(test_db, project_id, test_result_id=result_id)) == expected
        assert read(build_rows(subject, metrics, {}, {})) == expected

        judged = {name: row[0] for name, row in expected.items() if row[0] is not None}
        errored = set(cases) - set(judged)
        assert {
            name for name in cases if classify_metrics({name: metrics[name]})[0] == Execution.ERROR
        } == errored
        assert get_unjudged_metrics_for_run(test_db, run.id) == {
            (str(result_id), name): MetricEntryKey.ERROR for name in errored
        }
        assert _verdicts({"metrics": metrics}) == judged
        result = SimpleNamespace(execution=Execution.OK.value, test_metrics={"metrics": metrics})
        assert {row["name"]: row["passed"] for row in _metric_counts([result])} == judged

    def test_production_turns_and_one_copy_of_the_conversation(
        self, test_db, migration_ops, test_org_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        trace_id = uuid.uuid4().hex
        conversation = {"conversation_metrics": {"metrics": {"Goal": {"is_successful": True}}}}
        turn = {"turn_metrics": {"metrics": {"Fast": {"is_successful": False, "spans": [UNIT]}}}}
        first = _insert_span(
            conn, test_org_id, project_id, trace_id, "1" * 16, None, 0, {**turn, **conversation}
        )
        second = _insert_span(conn, test_org_id, project_id, trace_id, "2" * 16, None, 1, turn)
        conn.execute(
            sa.text("UPDATE trace SET trace_metrics = trace_metrics || :c WHERE id = :s"),
            {"c": json.dumps(conversation), "s": second},
        )

        backfill.upgrade()

        rows = _rows(test_db, project_id, trace_id=trace_id)
        keys = sorted(
            (r["metric_name"], r["level"], r["subject_span_id"] or "", str(r["span_row_id"]))
            for r in rows
        )
        assert keys == sorted(
            [
                ("Goal", "metric", "", str(first)),
                ("Fast", "metric", "1" * 16, str(first)),
                ("Fast", "unit", "1" * 16, str(first)),
                ("Fast", "metric", "2" * 16, str(second)),
                ("Fast", "unit", "2" * 16, str(second)),
            ]
        )
        assert {r["source"] for r in rows} == {"trace"}
        assert {r["environment"] for r in rows} == {"production"}

    def test_a_conversation_held_only_by_a_later_root_hangs_off_the_first_root(
        self, test_db, migration_ops, test_org_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        trace_id = uuid.uuid4().hex
        conversation = {
            "conversation_metrics": {"metrics": {"Goal": {"is_successful": True, "spans": [UNIT]}}}
        }
        first = _insert_span(conn, test_org_id, project_id, trace_id, "1" * 16, None, 0)
        _insert_span(conn, test_org_id, project_id, trace_id, "2" * 16, None, 1, conversation)

        backfill.upgrade()

        rows = _rows(test_db, project_id, trace_id=trace_id)
        assert sorted((r["metric_name"], r["level"]) for r in rows) == [
            ("Goal", "metric"),
            ("Goal", "unit"),
        ]
        assert {str(r["span_row_id"]) for r in rows} == {str(first)}

    def test_a_rerun_writes_nothing_twice_and_keeps_results_outside_a_project(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, None)
        orphan = _insert_result(conn, test_org_id, authenticated_user_id, None, TEST_METRICS)
        scope_to_project(test_db, project_id)
        result_id = _insert_result(
            conn, test_org_id, authenticated_user_id, project_id, TEST_METRICS
        )

        backfill.upgrade()
        backfill.upgrade()

        assert len(_rows(test_db, project_id, test_result_id=result_id)) == 4
        outside = _rows(test_db, None, test_result_id=orphan)
        assert len(outside) == 4 and {r["project_id"] for r in outside} == {None}


BAD_METRICS = {
    "metrics": {
        "Odd": {
            "is_successful": "maybe",
            "score": {"not": "a number"},
            "override": {"original_value": "sometimes"},
            "spans": [
                {"span_id": "s" * 40, "trace_id": "t" * 50, "turn": "abc", "is_successful": 1},
                {"span_id": "d" * 16, "turn": 99999999, "is_successful": True},
                {"span_id": "e" * 16, "turn": -3, "is_successful": False},
                "not a unit",
            ],
        }
    }
}


@pytest.mark.integration
class TestBackfillWithBadJson:
    def test_malformed_entries_give_nulls_not_an_error(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        result_id = _insert_result(
            conn, test_org_id, authenticated_user_id, project_id, BAD_METRICS
        )

        backfill.upgrade()

        rows = _rows(test_db, project_id, test_result_id=result_id)
        metric = next(r for r in rows if r["level"] == "metric")
        assert (metric["is_successful"], metric["score"], metric["automated_success"]) == (
            None,
            None,
            None,
        )
        units = sorted(
            (r["unit_index"], r["unit_span_id"], r["is_successful"])
            for r in rows
            if r["level"] == "unit"
        )
        assert units == [(0, None, None), (1, "d" * 16, True), (2, "e" * 16, False)]


@pytest.mark.integration
class TestBackfillScope:
    def test_a_span_of_another_project_is_not_matched(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        conn = test_db.connection()
        other = models.Project(
            name=f"Other {uuid.uuid4().hex[:8]}",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(other)
        test_db.flush()
        trace_id = uuid.uuid4().hex
        scope_to_project(test_db, str(other.id))
        _insert_span(conn, test_org_id, str(other.id), trace_id, "c" * 16, "e" * 16, 0)
        scope_to_project(test_db, project_id)
        metrics = {
            "metrics": {"M": {"is_successful": True, "spans": [{**UNIT, "trace_id": trace_id}]}}
        }
        result_id = _insert_result(conn, test_org_id, authenticated_user_id, project_id, metrics)

        backfill.upgrade()

        [unit] = [
            r for r in _rows(test_db, project_id, test_result_id=result_id) if r["level"] == "unit"
        ]
        assert unit["span_row_id"] is None


@pytest.mark.integration
class TestReconcile:
    def test_only_recent_subjects_without_rows_are_written(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        from rhesis.backend.alembic.utils.metric_result_backfill import backfill as run

        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        recent = _insert_result(conn, test_org_id, authenticated_user_id, project_id, TEST_METRICS)
        old = _insert_result(conn, test_org_id, authenticated_user_id, project_id, TEST_METRICS)
        conn.execute(
            sa.text("UPDATE test_result SET created_at = now() - interval '2 days' WHERE id = :r"),
            {"r": old},
        )

        first = run(conn, since=datetime.now(timezone.utc) - timedelta(hours=6))
        again = run(conn, since=datetime.now(timezone.utc) - timedelta(hours=6))

        assert len(_rows(test_db, project_id, test_result_id=recent)) == 4
        assert _rows(test_db, project_id, test_result_id=old) == []
        assert first >= 4 and again == 0

    def test_the_job_runs_it_on_its_own_connection(self, monkeypatch):
        from unittest.mock import MagicMock

        from rhesis.backend.jobs import metric_results as job

        connection = MagicMock()
        monkeypatch.setattr(job.engine, "connect", lambda: connection)
        seen = {}
        monkeypatch.setattr(job, "reconcile", lambda conn: seen.setdefault("conn", conn) and 3)

        assert job.reconcile_metric_results.run() == 3
        assert seen["conn"] is connection.__enter__.return_value


@pytest.mark.integration
class TestBatches:
    def test_pages_through_every_subject_and_skips_those_with_nothing_to_write(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        from rhesis.backend.alembic.utils.metric_result_backfill import backfill_scope

        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        results = [
            _insert_result(conn, test_org_id, authenticated_user_id, project_id, TEST_METRICS)
            for _ in range(3)
        ]
        # Its only entry has no verdict, so it gives no rows and stays pending: paging by id
        # must still move past it.
        _insert_result(
            conn, test_org_id, authenticated_user_id, project_id, {"metrics": {"L": {"score": 1}}}
        )

        written = backfill_scope(conn, test_org_id, project_id, batch_size=1)

        assert written == 12
        for result_id in results:
            assert len(_rows(test_db, project_id, test_result_id=result_id)) == 4


CITED = [{"index": 2, "span_id": "c" * 16, "kind": "tool.invoke", "name": "issue_refund"}]


@pytest.mark.integration
class TestBackfillCitations:
    def test_citations_are_copied_once_the_column_exists(
        self, test_db, migration_ops, test_org_id, authenticated_user_id, project_id
    ):
        conn = test_db.connection()
        scope_to_project(test_db, project_id)
        metrics = {
            "metrics": {
                "Trajectory": {
                    "is_successful": False,
                    "relevant_spans": [3, {"index": "x"}, {"index": 1, "name": 5}, *CITED],
                },
                "Refunds": {
                    "is_successful": True,
                    "spans": [{**UNIT, "relevant_spans": CITED}, {**UNIT, "relevant_spans": 3}],
                },
            }
        }
        result_id = _insert_result(conn, test_org_id, authenticated_user_id, project_id, metrics)

        backfill.upgrade()

        rows = _rows(test_db, project_id, test_result_id=result_id)
        cited = {(r["metric_name"], r["unit_index"]): r["relevant_spans"] for r in rows}
        assert cited == {
            ("Trajectory", None): CITED,
            ("Refunds", None): None,
            ("Refunds", 0): CITED,
            ("Refunds", 1): None,
        }
