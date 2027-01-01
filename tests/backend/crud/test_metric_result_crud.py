"""Storing metric results as rows: replace by subject, read by trace and test result."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricResultLevel, MetricResultSource
from rhesis.backend.app.crud.metric_result import (
    SubjectKey,
    metric_ids_by_name,
    move_trace_rows,
    replace_results,
    results_for_test_results,
    results_for_trace,
    set_metric_override,
)


def make_test_result(db, organization_id, project_id, user_id, status_id, endpoint_id):
    """A test result in a run, in ``project_id``."""
    config = models.TestConfiguration(
        organization_id=organization_id, user_id=user_id, endpoint_id=endpoint_id
    )
    db.add(config)
    db.flush()
    run = models.TestRun(
        name="Run",
        user_id=user_id,
        organization_id=organization_id,
        status_id=status_id,
        test_configuration_id=config.id,
    )
    test = models.Test(user_id=user_id, organization_id=organization_id)
    db.add_all([run, test])
    db.flush()
    result = models.TestResult(
        test_run_id=run.id,
        test_configuration_id=config.id,
        test_id=test.id,
        organization_id=organization_id,
        project_id=project_id,
        user_id=user_id,
    )
    db.add(result)
    db.flush()
    return result


def row(org_id, project_id, name, level=MetricResultLevel.METRIC, **values):
    return {
        "organization_id": org_id,
        "project_id": project_id,
        "source": values.pop("source", MetricResultSource.TEST.value),
        "level": level.value,
        "metric_name": name,
        "occurred_at": datetime.now(timezone.utc),
        **values,
    }


def stored(db, **criteria):
    db.expire_all()
    return db.query(models.MetricResult).filter_by(**criteria).all()


@pytest.fixture
def result(test_db, test_organization, db_project, db_user, db_status, db_endpoint):
    return make_test_result(
        test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
    )


@pytest.mark.integration
class TestReplaceResults:
    def test_writes_the_metric_and_its_units(self, test_db, result):
        key = SubjectKey.for_test_result(result.id)
        rows = [
            row(result.organization_id, result.project_id, "m", test_result_id=result.id),
            row(
                result.organization_id,
                result.project_id,
                "m",
                MetricResultLevel.UNIT,
                test_result_id=result.id,
                unit_span_id="a" * 16,
                unit_index=0,
                is_successful=False,
            ),
        ]

        assert replace_results(test_db, key, ["m"], rows) == 2

        levels = sorted(r.level for r in stored(test_db, test_result_id=result.id))
        assert levels == [MetricResultLevel.METRIC.value, MetricResultLevel.UNIT.value]

    def test_a_rescore_replaces_only_the_metrics_it_ran(self, test_db, result):
        key = SubjectKey.for_test_result(result.id)
        org, project = result.organization_id, result.project_id
        replace_results(
            test_db,
            key,
            ["m", "other"],
            [
                row(org, project, "m", test_result_id=result.id, is_successful=False),
                row(org, project, "other", test_result_id=result.id, is_successful=True),
                row(
                    org,
                    project,
                    "m",
                    MetricResultLevel.UNIT,
                    test_result_id=result.id,
                    unit_span_id="b" * 16,
                    unit_index=0,
                ),
            ],
        )

        replace_results(
            test_db, key, ["m"], [row(org, project, "m", test_result_id=result.id, score=1.0)]
        )

        rows = {(r.metric_name, r.level): r for r in stored(test_db, test_result_id=result.id)}
        assert set(rows) == {("m", "metric"), ("other", "metric")}
        assert rows[("m", "metric")].score == 1.0

    def test_a_production_turn_and_the_conversation_are_kept_apart(self, test_db, result):
        org, project = result.organization_id, result.project_id
        trace_id = uuid4().hex
        trace = MetricResultSource.TRACE.value
        replace_results(
            test_db,
            SubjectKey.for_trace(project, trace_id, "1" * 16),
            ["m"],
            [row(org, project, "m", source=trace, trace_id=trace_id, subject_span_id="1" * 16)],
        )
        replace_results(
            test_db,
            SubjectKey.for_trace(project, trace_id, None),
            ["m"],
            [row(org, project, "m", source=trace, trace_id=trace_id)],
        )
        replace_results(
            test_db,
            SubjectKey.for_trace(project, trace_id, None),
            ["m"],
            [row(org, project, "m", source=trace, trace_id=trace_id, score=0.5)],
        )

        rows = results_for_trace(test_db, project, trace_id)
        assert sorted((r.subject_span_id or "", r.score or 0) for r in rows) == [
            ("", 0.5),
            ("1" * 16, 0),
        ]

    def test_a_double_write_is_refused(self, test_db, result):
        org, project = result.organization_id, result.project_id
        twice = [row(org, project, "m", test_result_id=result.id) for _ in range(2)]

        with pytest.raises(IntegrityError):
            replace_results(test_db, SubjectKey.for_test_result(result.id), [], twice)
            test_db.flush()
        test_db.rollback()


@pytest.mark.integration
class TestReads:
    def test_rows_by_test_result(self, test_db, result):
        org, project = result.organization_id, result.project_id
        replace_results(
            test_db,
            SubjectKey.for_test_result(result.id),
            ["m"],
            [row(org, project, "m", test_result_id=result.id)],
        )

        found = results_for_test_results(test_db, [result.id, uuid4()])

        assert list(found) == [result.id]

    def test_an_override_updates_the_combined_row(self, test_db, result):
        org, project = result.organization_id, result.project_id
        key = SubjectKey.for_test_result(result.id)
        replace_results(
            test_db,
            key,
            ["m"],
            [
                row(org, project, "m", test_result_id=result.id, not_applicable=True),
                row(
                    org,
                    project,
                    "m",
                    MetricResultLevel.UNIT,
                    test_result_id=result.id,
                    unit_span_id="c" * 16,
                    unit_index=0,
                    is_successful=False,
                ),
            ],
        )

        set_metric_override(test_db, key, "m", True, None, True, False)

        rows = {r.level: r for r in stored(test_db, test_result_id=result.id)}
        metric = rows[MetricResultLevel.METRIC.value]
        assert (metric.is_successful, metric.automated_success, metric.has_override) == (
            True,
            None,
            True,
        )
        assert metric.not_applicable is False
        assert rows[MetricResultLevel.UNIT.value].is_successful is False

    def test_metric_ids_only_for_unambiguous_names(self, test_db, test_organization, db_user):
        def metric(name):
            return models.Metric(
                name=name,
                evaluation_prompt="p",
                score_type="numeric",
                organization_id=test_organization.id,
                user_id=db_user.id,
            )

        one = metric(f"one-{uuid4()}")
        twin = f"twin-{uuid4()}"
        twins = [metric(twin) for _ in "ab"]
        test_db.add_all([one, *twins])
        test_db.flush()

        assert metric_ids_by_name(test_db, [one.name, twin, "missing"]) == {one.name: one.id}


@pytest.mark.integration
class TestMoveTraceRows:
    @pytest.fixture
    def save(self, test_db, result):
        """Store a result on a trace: of the turn ``subject_span_id``, else of all of it."""

        def save(trace_id, name, level=MetricResultLevel.METRIC, **values):
            values = {"source": MetricResultSource.TRACE.value, "trace_id": trace_id, **values}
            values = row(result.organization_id, result.project_id, name, level, **values)
            test_db.add(models.MetricResult(**values))
            test_db.flush()

        return save

    def test_results_follow_their_turn(self, test_db, result, save):
        source, target, turn = uuid4().hex, uuid4().hex, "2" * 16
        save(target, "m", subject_span_id="1" * 16)
        save(source, "m", subject_span_id=turn)
        save(source, "m", MetricResultLevel.UNIT, subject_span_id=turn, unit_index=0)
        save(source, "m", source=MetricResultSource.TEST.value, test_result_id=result.id)

        move_trace_rows(test_db, result.project_id, source, target)

        assert stored(test_db, trace_id=source) == []
        moved = [r for r in stored(test_db, trace_id=target) if r.subject_span_id != "1" * 16]
        assert sorted((r.source, r.level, r.subject_span_id) for r in moved) == [
            ("test", "metric", None),
            ("trace", "metric", turn),
            ("trace", "unit", turn),
        ]

    def test_a_conversation_keeps_one_result_per_metric(self, test_db, result, save):
        source, target = uuid4().hex, uuid4().hex
        save(target, "judged in both", score=1.0)
        save(source, "judged in both", score=0.0)
        save(source, "judged in both", MetricResultLevel.UNIT, unit_index=0, score=0.0)
        save(source, "judged in one", score=0.5)

        move_trace_rows(test_db, result.project_id, source, target)

        assert stored(test_db, trace_id=source) == []
        assert {r.metric_name: r.score for r in stored(test_db, trace_id=target)} == {
            "judged in both": 1.0,
            "judged in one": 0.5,
        }


@pytest.mark.integration
class TestDeletion:
    def test_deleting_the_test_result_takes_its_rows(self, test_db, result):
        org, project = result.organization_id, result.project_id
        replace_results(
            test_db,
            SubjectKey.for_test_result(result.id),
            ["m"],
            [row(org, project, "m", test_result_id=result.id)],
        )

        result_id = result.id
        test_db.delete(result)
        test_db.flush()

        assert stored(test_db, test_result_id=result_id) == []


@pytest.mark.integration
class TestOneTraceInTwoProjects:
    def test_each_project_keeps_its_own_rows(self, test_db, result, db_user):
        from tests.backend.fixtures.rls import scope_to_project

        org, first = result.organization_id, result.project_id
        other = models.Project(name=f"Other {uuid4().hex[:6]}", organization_id=org)
        test_db.add(other)
        test_db.flush()
        trace_id = uuid4().hex
        trace = MetricResultSource.TRACE.value

        def write(project, score):
            scope_to_project(test_db, project)
            replace_results(
                test_db,
                SubjectKey.for_trace(project, trace_id, None),
                ["m"],
                [row(org, project, "m", source=trace, trace_id=trace_id, score=score)],
            )
            test_db.flush()

        write(first, 1.0)
        write(other.id, 0.0)
        write(other.id, 0.5)

        assert [r.score for r in results_for_trace(test_db, other.id, trace_id)] == [0.5]
        scope_to_project(test_db, first)
        assert [r.score for r in results_for_trace(test_db, first, trace_id)] == [1.0]
