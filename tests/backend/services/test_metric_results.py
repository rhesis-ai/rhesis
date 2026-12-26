"""Metric results written as rows: what each evaluation stores, and what a re-run replaces."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from rhesis.telemetry.schemas import SpanKind, StatusCode

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricResultLevel, MetricResultSource
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.database import bind_scope_to_session
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.metric_results import (
    Subject,
    build_rows,
    override_state,
    store_trace_rows,
)
from rhesis.backend.app.services.telemetry.span_storage import store_spans
from rhesis.backend.metrics.result_builder import MetricResultBuilder
from tests.backend.crud.test_metric_result_crud import make_test_result

ORG, PROJECT = uuid4(), uuid4()
NOW = datetime.now(timezone.utc)

PER_SPAN = {
    "is_successful": False,
    "score": 0.0,
    "reason": "1 of 2 tool calls passed.",
    "target": "tool_call",
    "matched": 2,
    "passed": 1,
    "label": "tool calls",
    "spans": [
        {
            "span_id": "a" * 16,
            "trace_id": "t" * 32,
            "name": "lookup",
            "kind": "tool.invoke",
            "agent": "support",
            "score": 1.0,
            "is_successful": True,
            "reason": "ok",
        },
        {
            "span_id": "b" * 16,
            "trace_id": "t" * 32,
            "name": "refund",
            "kind": "tool.invoke",
            "score": 0.0,
            "is_successful": False,
            "reason": "4.2 s",
            "measured": 4200,
            "expected": 3000,
        },
    ],
}


def _subject(**values):
    return Subject(
        key=values.pop("key", SubjectKey.for_test_result(uuid4())),
        organization_id=ORG,
        project_id=PROJECT,
        occurred_at=NOW,
        **values,
    )


@pytest.mark.unit
class TestBuildRows:
    def test_one_metric_row_and_one_row_per_unit(self):
        subject = _subject(trace_id="t" * 32)
        metric_id = uuid4()

        rows = build_rows(subject, {"Refunds": PER_SPAN}, {"Refunds": metric_id}, {})

        metric, first, second = rows
        assert metric["level"] == MetricResultLevel.METRIC.value
        assert (metric["is_successful"], metric["target"], metric["unit_index"]) == (
            False,
            "tool_call",
            None,
        )
        assert {row["metric_id"] for row in rows} == {metric_id}
        assert [r["level"] for r in (first, second)] == [MetricResultLevel.UNIT.value] * 2
        assert (first["span_name"], first["span_kind"], first["agent_name"]) == (
            "lookup",
            "tool.invoke",
            "support",
        )
        assert (second["unit_index"], second["measured"], second["agent_name"]) == (1, 4200, None)
        assert second["expected"] == 3000
        assert first["source"] == MetricResultSource.TEST.value

    def test_a_turn_unit_is_indexed_by_its_turn(self):
        entry = {**PER_SPAN, "spans": [{**PER_SPAN["spans"][0], "turn": 3}]}

        _, unit = build_rows(_subject(), {"m": entry}, {}, {})

        assert unit["unit_index"] == 3

    def test_a_unit_without_a_span_id_is_kept_without_one(self):
        reported = {k: v for k, v in PER_SPAN["spans"][0].items() if k != "span_id"}
        entry = {**PER_SPAN, "spans": [reported, reported]}

        _, first, second = build_rows(_subject(), {"m": entry}, {}, {})

        assert (first["unit_span_id"], first["unit_index"], second["unit_index"]) == (None, 0, 1)

    def test_a_stored_span_resolves_its_row(self):
        row_id = uuid4()
        rows = build_rows(_subject(), {"m": PER_SPAN}, {}, {("t" * 32, "a" * 16): row_id})

        assert [row["span_row_id"] for row in rows] == [None, row_id, None]

    def test_not_applicable_categorical_and_cut_reasons(self):
        metrics = {
            "na": {"is_successful": None, "not_applicable": True, "reason": "none"},
            "tone": {"is_successful": True, "score": "polite", "reason": "x" * 5000},
            "legacy": {"score": 1.0},
        }

        rows = {row["metric_name"]: row for row in build_rows(_subject(), metrics, {}, {})}

        assert set(rows) == {"na", "tone"}
        assert rows["na"]["not_applicable"] is True and rows["na"]["is_successful"] is None
        assert (rows["tone"]["score"], rows["tone"]["score_label"]) == (None, "polite")
        assert len(rows["tone"]["reason"]) == 4000

    def test_an_override_keeps_the_automated_verdict(self):
        entry = {"is_successful": True, "override": {"original_value": False}}

        assert override_state(entry) == (False, True)
        assert override_state({"is_successful": True, "override": {}}) == (True, False)


_JUDGE = {"backend": "rhesis", "name": "Tone", "class_name": "NumericJudge"}
RATE_LIMITED = MetricResultBuilder.error(
    reason="Evaluation failed: rate limited", error="rate limited", **_JUDGE
)


class TestErroredMetrics:
    """A metric that could not judge has no verdict and no score to count."""

    @pytest.mark.parametrize(
        ("entry", "expected"),
        [
            (RATE_LIMITED, (None, None, None)),
            (MetricResultBuilder.timeout(**_JUDGE), (None, None, None)),
            # A judge that scored 0.0 did judge.
            ({"is_successful": False, "score": 0.0}, (False, 0.0, False)),
            ({"is_successful": False, "score": 0.0, "error": None}, (False, 0.0, False)),
            ({"is_successful": True, "score": 5.0, "error": ""}, (True, 5.0, True)),
        ],
        ids=["error", "timeout", "zero-fail", "null-error", "empty-error"],
    )
    def test_only_a_metric_that_judged_has_a_verdict_and_a_score(self, entry, expected):
        [row] = build_rows(_subject(), {"Tone": entry}, {}, {})

        assert (row["is_successful"], row["score"], row["automated_success"]) == expected
        assert row["not_applicable"] is False

    def test_the_reason_is_kept(self):
        [row] = build_rows(_subject(), {"Tone": RATE_LIMITED}, {}, {})

        assert row["reason"] == "Evaluation failed: rate limited"


def _stored_rows(db, **criteria):
    db.expire_all()
    return db.query(models.MetricResult).filter_by(**criteria).all()


def _store_trace(db, organization_id, project_id, trace_id=None):
    trace_id = trace_id or uuid4().hex
    start = datetime.now(timezone.utc)
    spans = [
        OTELSpanCreate(
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent,
            project_id=project_id,
            environment="production",
            span_name=name,
            span_kind=SpanKind.SERVER,
            start_time=start + timedelta(milliseconds=i),
            end_time=start + timedelta(milliseconds=i + 100),
            status_code=StatusCode.OK,
            attributes={},
        )
        for i, (span_id, parent, name) in enumerate(
            [("1" * 16, None, "function.chat"), ("a" * 16, "1" * 16, "function.lookup")]
        )
    ]
    return trace_id, store_spans(db, spans, organization_id)


@pytest.mark.integration
class TestProductionRows:
    def test_a_turn_writes_rows_on_its_spans_and_a_rerun_replaces_them(
        self, test_db, test_organization, db_project
    ):
        trace_id, (root, child) = _store_trace(
            test_db, str(test_organization.id), str(db_project.id)
        )
        entry = {**PER_SPAN, "spans": [{**PER_SPAN["spans"][0], "trace_id": trace_id}]}

        store_trace_rows(test_db, root, root.span_id, {"m": entry}, [])
        store_trace_rows(test_db, root, root.span_id, {"m": {**entry, "score": 0.5}}, [])

        rows = {row.level: row for row in _stored_rows(test_db, trace_id=trace_id)}
        assert set(rows) == {"metric", "unit"}
        metric, unit = rows["metric"], rows["unit"]
        assert (metric.source, metric.subject_span_id, metric.span_row_id) == (
            "trace",
            root.span_id,
            root.id,
        )
        assert (metric.score, metric.environment) == (0.5, "production")
        assert (unit.unit_span_id, unit.span_row_id) == (child.span_id, child.id)

    def test_conversation_results_sit_beside_the_turns(
        self, test_db, test_organization, db_project
    ):
        trace_id, (root, _) = _store_trace(test_db, str(test_organization.id), str(db_project.id))
        verdict = {"m": {"is_successful": True}}

        store_trace_rows(test_db, root, root.span_id, verdict, [])
        store_trace_rows(test_db, root, None, verdict, [])

        subjects = sorted(r.subject_span_id or "" for r in _stored_rows(test_db, trace_id=trace_id))
        assert subjects == ["", root.span_id]

    def test_deleting_a_span_takes_its_unit_rows(self, test_db, test_organization, db_project):
        trace_id, (root, child) = _store_trace(
            test_db, str(test_organization.id), str(db_project.id)
        )
        entry = {**PER_SPAN, "spans": [{**PER_SPAN["spans"][0], "trace_id": trace_id}]}
        store_trace_rows(test_db, root, root.span_id, {"m": entry}, [])

        test_db.delete(child)
        test_db.flush()

        assert [r.level for r in _stored_rows(test_db, trace_id=trace_id)] == ["metric"]


@pytest.mark.integration
class TestTestRunRows:
    def test_a_stored_test_result_gets_its_rows(
        self, test_db, test_organization, db_project, db_user, db_status, db_endpoint
    ):
        from rhesis.backend.jobs.execution.executors.results import create_test_result_record

        template = make_test_result(
            test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
        )
        test = test_db.get(models.Test, template.test_id)
        # As a batch run does: its session stamps the project on the results it writes.
        bind_scope_to_session(
            test_db, str(test_organization.id), str(db_user.id), str(db_project.id)
        )

        result_id = create_test_result_record(
            db=test_db,
            test=test,
            test_config_id=str(template.test_configuration_id),
            test_run_id=str(template.test_run_id),
            test_id=str(test.id),
            organization_id=str(test_organization.id),
            user_id=str(db_user.id),
            execution_time=10.0,
            metrics_results={"Refunds": PER_SPAN},
            processed_result={"output": "hi", "status_code": 200},
        )

        rows = _stored_rows(test_db, test_result_id=result_id)
        assert sorted(r.level for r in rows) == ["metric", "unit", "unit"]
        assert {(r.test_run_id, r.project_id) for r in rows} == {
            (template.test_run_id, db_project.id)
        }
        # The units say which trace they sit in, though this result has no stored trace.
        assert {r.trace_id for r in rows if r.level == "unit"} == {"t" * 32}

    def test_an_endpoint_error_stores_no_rows(
        self, test_db, test_organization, db_project, db_user, db_status, db_endpoint
    ):
        from rhesis.backend.jobs.execution.executors.results import create_test_result_record

        template = make_test_result(
            test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
        )
        test = test_db.get(models.Test, template.test_id)
        # As a batch run does: its session stamps the project on the results it writes.
        bind_scope_to_session(
            test_db, str(test_organization.id), str(db_user.id), str(db_project.id)
        )

        result_id = create_test_result_record(
            db=test_db,
            test=test,
            test_config_id=str(template.test_configuration_id),
            test_run_id=str(template.test_run_id),
            test_id=str(test.id),
            organization_id=str(test_organization.id),
            user_id=str(db_user.id),
            execution_time=10.0,
            metrics_results={"Refunds": PER_SPAN},
            processed_result={"error": "boom", "status_code": 500},
        )

        assert _stored_rows(test_db, test_result_id=result_id) == []


@pytest.mark.integration
class TestOverrides:
    def test_an_override_and_its_revert_follow_the_row(
        self, test_db, test_organization, db_project, db_user, db_status, db_endpoint
    ):
        from rhesis.backend.app.services.annotation_override.test_result import (
            _apply_metric_override,
        )
        from rhesis.backend.app.services.metric_results import (
            store_test_result_rows,
            test_result_subject,
        )

        result = make_test_result(
            test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
        )
        result.test_metrics = {"metrics": {"Refunds": dict(PER_SPAN)}}
        test_db.flush()
        bind_scope_to_session(
            test_db, str(test_organization.id), str(db_user.id), str(db_project.id)
        )
        subject = test_result_subject(
            test_db, result.id, result.organization_id, result.test_run_id
        )
        store_test_result_rows(test_db, subject, result.test_metrics["metrics"])

        _apply_metric_override(result, "Refunds", True, str(uuid4()), str(db_user.id), "now")

        [metric] = [
            r for r in _stored_rows(test_db, test_result_id=result.id) if r.level == "metric"
        ]
        assert (metric.is_successful, metric.automated_success, metric.has_override) == (
            True,
            False,
            True,
        )


@pytest.mark.unit
class TestOverridesOfErroredMetrics:
    """A reviewer's verdict counts where the metric had none, a Fail as much as a Pass."""

    @staticmethod
    def _row(db, **criteria):
        db.flush()
        [row] = _stored_rows(db, **criteria)
        return row.is_successful, row.automated_success, row.has_override, row.score

    @pytest.mark.parametrize("passed", [True, False], ids=["pass", "fail"])
    def test_on_a_test_result(
        self,
        test_db,
        test_organization,
        db_project,
        db_user,
        db_status,
        db_endpoint,
        passed,
    ):
        from rhesis.backend.app.services.annotation_override.test_result import (
            _apply_metric_override,
            _revert_metric_override,
        )
        from rhesis.backend.app.services.metric_results import (
            store_test_result_rows,
            test_result_subject,
        )

        result = make_test_result(
            test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
        )
        result.test_metrics = {"metrics": {"Tone": dict(RATE_LIMITED)}}
        test_db.flush()
        bind_scope_to_session(
            test_db, str(test_organization.id), str(db_user.id), str(db_project.id)
        )
        subject = test_result_subject(
            test_db, result.id, result.organization_id, result.test_run_id
        )
        store_test_result_rows(test_db, subject, result.test_metrics["metrics"])
        assert self._row(test_db, test_result_id=result.id) == (None, None, False, None)

        # Changing one's mind first must not bring the error back over the verdict.
        for verdict in (not passed, passed):
            _apply_metric_override(result, "Tone", verdict, "ann", str(db_user.id), "now")

        assert self._row(test_db, test_result_id=result.id) == (passed, None, True, None)

        _revert_metric_override(test_db, result, "Tone", "ann", None)

        assert result.test_metrics["metrics"]["Tone"] == RATE_LIMITED
        assert self._row(test_db, test_result_id=result.id) == (None, None, False, None)

    @pytest.mark.parametrize("passed", [True, False], ids=["pass", "fail"])
    def test_on_a_trace(self, passed):
        from rhesis.backend.app.services.annotation_override.trace import _override_entry

        entry = dict(RATE_LIMITED)
        for verdict in (not passed, passed):
            _override_entry(entry, verdict, "ann", "user", "now")

        assert entry["is_successful"] is passed and "error" not in entry
        assert entry["override"]["original_error"] == "rate limited"
        assert override_state(entry) == (None, True)


class TestMetricIdsFromTheEvaluator:
    def test_each_result_carries_the_id_of_the_metric_that_ran(self):
        from rhesis.backend.metrics.evaluator import _with_metric_ids
        from rhesis.sdk.metrics import MetricConfig

        first = str(uuid4())
        configs = [
            MetricConfig(name="Tone", id=first),
            MetricConfig(name="Twin", id=str(uuid4())),
            MetricConfig(name="Twin", id=str(uuid4())),
        ]
        results = {"Tone": {"is_successful": True}, "Twin": {"is_successful": True}}

        stamped = _with_metric_ids(results, configs)

        assert stamped["Tone"]["metric_id"] == first
        # Two metrics of one name in a single evaluation: which one produced it is unknown.
        assert "metric_id" not in stamped["Twin"]

    def test_the_stamped_id_wins_over_the_name(self):
        stamped, named = uuid4(), uuid4()
        metrics = {"Tone": {"is_successful": True, "metric_id": str(stamped)}}

        [row] = build_rows(_subject(), metrics, {"Tone": named}, {})

        assert row["metric_id"] == str(stamped)


def _metric(db, organization_id, user_id, name):
    metric = models.Metric(
        name=name,
        evaluation_prompt="p",
        score_type="numeric",
        organization_id=organization_id,
        user_id=user_id,
    )
    db.add(metric)
    db.flush()
    return metric


@pytest.mark.integration
class TestMetricsSharingAName:
    def test_a_run_stores_the_metric_that_ran_not_a_namesake(
        self, test_db, test_organization, db_project, db_user, db_status, db_endpoint
    ):
        from rhesis.backend.jobs.execution.executors.results import create_test_result_record

        name = f"Accuracy {uuid4().hex[:6]}"
        ran = _metric(test_db, test_organization.id, db_user.id, name)
        _metric(test_db, test_organization.id, db_user.id, name)
        template = make_test_result(
            test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
        )
        bind_scope_to_session(
            test_db, str(test_organization.id), str(db_user.id), str(db_project.id)
        )

        result_id = create_test_result_record(
            db=test_db,
            test=test_db.get(models.Test, template.test_id),
            test_config_id=str(template.test_configuration_id),
            test_run_id=str(template.test_run_id),
            test_id=str(template.test_id),
            organization_id=str(test_organization.id),
            user_id=str(db_user.id),
            execution_time=10.0,
            metrics_results={name: {"is_successful": True, "metric_id": str(ran.id)}},
            processed_result={"output": "hi", "status_code": 200},
        )

        [row] = _stored_rows(test_db, test_result_id=result_id)
        assert row.metric_id == ran.id

    def test_a_name_lookup_leaves_an_ambiguous_name_without_an_id(
        self, test_db, test_organization, db_project, db_user
    ):
        from rhesis.backend.app.services.metric_results import store_metric_results

        name = f"Accuracy {uuid4().hex[:6]}"
        _metric(test_db, test_organization.id, db_user.id, name)
        _metric(test_db, test_organization.id, db_user.id, name)
        alone = _metric(test_db, test_organization.id, db_user.id, f"Alone {uuid4().hex[:6]}")
        trace_id = uuid4().hex
        subject = Subject(
            key=SubjectKey.for_trace(db_project.id, trace_id, None),
            organization_id=test_organization.id,
            project_id=db_project.id,
            occurred_at=NOW,
            trace_id=trace_id,
        )

        store_metric_results(
            test_db,
            subject,
            {name: {"is_successful": True}, alone.name: {"is_successful": False}},
            by_name=True,
        )

        ids = {row.metric_name: row.metric_id for row in _stored_rows(test_db, trace_id=trace_id)}
        assert ids == {name: None, alone.name: alone.id}


@pytest.mark.integration
def test_a_span_resolves_only_in_its_own_project(admin_test_db):
    """The same trace and span ids stored in two projects. As a role that bypasses RLS (the
    migration's), only the subject's project's row may come back."""
    from sqlalchemy import text

    from rhesis.backend.app.crud.telemetry import span_row_ids

    db = admin_test_db
    org = uuid4()
    db.execute(
        text("INSERT INTO organization (id, name) VALUES (:o, :n)"), {"o": org, "n": f"o-{org}"}
    )
    trace_id, span_id = uuid4().hex, "a" * 16
    rows = {}
    for label in ("mine", "theirs"):
        project = uuid4()
        db.execute(
            text("INSERT INTO project (id, name, organization_id) VALUES (:p, :n, :o)"),
            {"p": project, "n": label, "o": org},
        )
        rows[label] = (project, uuid4())
        db.execute(
            text(
                """
                INSERT INTO trace (id, trace_id, span_id, project_id, organization_id,
                    environment, span_name, span_kind, start_time, end_time, duration_ms,
                    status_code, attributes, events, links, resource)
                VALUES (:id, :t, :s, :p, :o, 'production', 'function.x', 'INTERNAL',
                    now(), now(), 1.0, 'OK', '{}', '[]', '[]', '{}')
                """
            ),
            {"id": rows[label][1], "t": trace_id, "s": span_id, "p": project, "o": org},
        )

    project, mine = rows["mine"]

    assert span_row_ids(db, org, project, trace_id, [span_id]) == {span_id: mine}
    assert span_row_ids(db, uuid4(), project, trace_id, [span_id]) == {}
    assert span_row_ids(db, org, None, trace_id, [span_id]) == {}
