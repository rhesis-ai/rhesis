"""Re-scoring some metrics of a production trace: each phase replaces those metrics' results
on its span, matched by metric id, and once every phase wrote, their results go from the
phases that didn't judge them again."""

import uuid

import pytest
from fastapi.testclient import TestClient

from rhesis.backend.app import models
from rhesis.backend.app.constants import TraceMetricsSection
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.services.telemetry.evaluation_results import (
    record_conversation_results,
    record_turn_results,
    remove_stale_results,
    rescore_match,
)
from rhesis.backend.app.services.telemetry.span_metrics import span_trace_metrics
from tests.backend.fixtures.rls import scope_to_project
from tests.backend.routes.test_annotations import _create_annotation

TURN = TraceMetricsSection.TURN
CONVERSATION = TraceMetricsSection.CONVERSATION


@pytest.fixture
def metric(test_db, test_organization, authenticated_user, first_root):
    """Makes a metric with a name; its id is what results are matched by."""

    def make(name):
        scope_to_project(test_db, first_root.project_id)
        created = models.Metric(
            name=name,
            class_name="NumericJudge",
            evaluation_prompt="p",
            score_type="numeric",
            organization_id=test_organization.id,
            user_id=authenticated_user.id,
        )
        test_db.add(created)
        test_db.commit()
        return created

    return make


def _section(*results):
    """``results`` as ``(key, metric, passed)``."""
    return {
        "execution_time": 1.0,
        "metrics": {
            key: {"is_successful": passed, "metric_id": str(m.id)} for key, m, passed in results
        },
    }


def _roots(db, span):
    return (
        db.query(models.Trace)
        .filter(models.Trace.trace_id == span.trace_id, models.Trace.parent_span_id.is_(None))
        .order_by(models.Trace.start_time)
        .all()
    )


def _match(db, span, *metrics):
    scope_to_project(db, span.project_id)
    return rescore_match(db, [str(m.id) for m in metrics])


def _turn(db, span, *results, rescored=None):
    scope_to_project(db, span.project_id)
    record_turn_results(db, span, _section(*results), [], rescored)


def _conversation(db, span, *results, rescored=None):
    scope_to_project(db, span.project_id)
    record_conversation_results(db, span, _section(*results), [], rescored)


def _remove_stale(db, span, rescored, written):
    scope_to_project(db, span.project_id)
    remove_stale_results(db, span.project_id, span.trace_id, rescored, written)


def _stored(db, span):
    db.expire_all()
    return db.get(models.Trace, span.id)


def _trace_metrics(db, span):
    """What the span serves as ``trace_metrics``, read from its rows."""
    return span_trace_metrics(db, _stored(db, span))


def _turn_metrics(db, span):
    return _trace_metrics(db, span)["turn_metrics"]["metrics"]


def _rows(db, span, m):
    return (
        db.query(models.MetricResult)
        .filter(
            models.MetricResult.trace_id == span.trace_id,
            models.MetricResult.metric_id == m.id,
        )
        .all()
    )


@pytest.mark.integration
class TestReScoringSomeMetrics:
    def test_the_other_metrics_stay(self, test_db, first_root, metric):
        fast, tone = metric("Fast"), metric("Tone")
        _turn(test_db, first_root, ("Fast", fast, True), ("Tone", tone, True))

        rescored = _match(test_db, first_root, fast)
        _turn(test_db, first_root, ("Fast", fast, False), rescored=rescored)

        stored = _turn_metrics(test_db, first_root)
        assert (stored["Fast"]["is_successful"], stored["Tone"]["is_successful"]) == (False, True)
        assert _stored(test_db, first_root).verdict == Verdict.FAIL.value
        assert len(_rows(test_db, first_root, tone)) == 1
        assert [row.is_successful for row in _rows(test_db, first_root, fast)] == [False]

    def test_a_renamed_metric_replaces_its_old_result(self, test_db, first_root, metric):
        fast = metric("Fast")
        _turn(test_db, first_root, ("Quick", fast, True))

        _turn(
            test_db,
            first_root,
            ("Fast", fast, False),
            rescored=_match(test_db, first_root, fast),
        )

        assert set(_turn_metrics(test_db, first_root)) == {"Fast"}
        assert [row.metric_name for row in _rows(test_db, first_root, fast)] == ["Fast"]

    def test_a_namesake_is_left_alone(self, test_db, first_root, metric):
        mine = metric(f"Tone {uuid.uuid4().hex[:4]}")
        theirs = metric(mine.name)
        _turn(test_db, first_root, (mine.name, mine, True), (f"{mine.name}_1", theirs, True))

        _turn(
            test_db,
            first_root,
            (mine.name, mine, False),
            rescored=_match(test_db, first_root, mine),
        )

        stored = _turn_metrics(test_db, first_root)
        assert stored[mine.name]["is_successful"] is False
        namesake = stored[f"{mine.name}_1"]
        assert (namesake["is_successful"], namesake["metric_id"]) == (True, str(theirs.id))
        assert [row.is_successful for row in _rows(test_db, first_root, theirs)] == [True]

    def test_a_new_result_sits_beside_a_namesakes(self, test_db, first_root, metric):
        mine = metric(f"Tone {uuid.uuid4().hex[:4]}")
        theirs = metric(mine.name)
        _turn(test_db, first_root, (mine.name, theirs, True))

        _turn(
            test_db,
            first_root,
            (mine.name, mine, False),
            rescored=_match(test_db, first_root, mine),
        )

        stored = _turn_metrics(test_db, first_root)
        assert {entry["metric_id"]: entry["is_successful"] for entry in stored.values()} == {
            str(theirs.id): True,
            str(mine.id): False,
        }

    def test_a_metric_moved_to_the_conversation_leaves_no_turn_result(
        self, test_db, first_root, metric
    ):
        goal, tone = metric("Goal"), metric("Tone")
        first, later = _roots(test_db, first_root)
        _turn(test_db, first, ("Goal", goal, True), ("Tone", tone, True))
        _turn(test_db, later, ("Goal", goal, True))

        rescored = _match(test_db, first, goal)
        _conversation(test_db, first, ("Goal", goal, False), rescored=rescored)
        # Until every phase wrote, the old turn results stay.
        assert "Goal" in _turn_metrics(test_db, later)
        _remove_stale(test_db, first, rescored, [(CONVERSATION, first.span_id)])

        assert set(_turn_metrics(test_db, first)) == {"Tone"}
        # A turn left with no result goes back to not evaluated.
        assert "turn_metrics" not in _trace_metrics(test_db, later)
        later = _stored(test_db, later)
        assert (later.execution, later.verdict) == (Execution.NOT_RUN.value, None)
        assert [row.subject_span_id for row in _rows(test_db, first, goal)] == [None]
        assert _stored(test_db, first).verdict == Verdict.FAIL.value

    def test_the_written_phases_keep_their_new_results(self, test_db, first_root, metric):
        fast = metric("Fast")
        first, later = _roots(test_db, first_root)
        rescored = _match(test_db, first, fast)
        _turn(test_db, first, ("Fast", fast, False), rescored=rescored)
        _turn(test_db, later, ("Fast", fast, True), rescored=rescored)

        _remove_stale(test_db, first, rescored, [(TURN, first.span_id), (TURN, later.span_id)])

        assert _turn_metrics(test_db, first)["Fast"]["is_successful"] is False
        assert _turn_metrics(test_db, later)["Fast"]["is_successful"] is True
        assert len(_rows(test_db, first, fast)) == 2

    def test_a_reviewers_metric_verdict_stays(
        self, authenticated_client: TestClient, test_db, first_root, statuses, metric
    ):
        _, fail_status = statuses
        goal, tone = metric("Goal"), metric("Tone")
        _conversation(test_db, first_root, ("Goal", goal, True), ("Tone", tone, True))
        _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "metric", "reference": "Goal"},
        )

        _conversation(
            test_db,
            first_root,
            ("Goal", goal, True),
            rescored=_match(test_db, first_root, goal),
        )

        entry = _trace_metrics(test_db, first_root)["conversation_metrics"]["metrics"]
        assert entry["Goal"]["is_successful"] is False
        assert entry["Goal"]["override"]["original_value"] is True
        [row] = [r for r in _rows(test_db, first_root, goal) if r.level == "metric"]
        assert (row.is_successful, row.automated_success, row.has_override) == (
            False,
            True,
            True,
        )

    def test_another_projects_trace_is_left_alone(
        self, test_db, first_root, test_organization, authenticated_user, metric
    ):
        from tests.backend.routes.test_annotations import _project_scope
        from tests.backend.routes.test_annotations_by_trace_id import _span

        fast = metric("Fast")
        other = models.Project(
            name="Other", organization_id=test_organization.id, user_id=authenticated_user.id
        )
        test_db.add(other)
        test_db.commit()
        with _project_scope(test_db, test_organization.id, authenticated_user.id, other.id):
            scope_to_project(test_db, other.id)
            twin = _span(other.id, test_organization.id, trace_id=first_root.trace_id)
            test_db.add(twin)
            test_db.commit()
            _turn(test_db, twin, ("Fast", fast, True))

        _remove_stale(test_db, first_root, _match(test_db, first_root, fast), [])

        with _project_scope(test_db, test_organization.id, authenticated_user.id, other.id):
            scope_to_project(test_db, other.id)
            assert _turn_metrics(test_db, twin)["Fast"]["is_successful"] is True
