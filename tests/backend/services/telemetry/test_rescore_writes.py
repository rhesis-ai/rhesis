"""Re-scoring some metrics of a production trace: their results go from every phase first,
then each phase merges the new results into what the span holds."""

import pytest
from fastapi.testclient import TestClient

from rhesis.backend.app import models
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.services.telemetry.evaluation_results import (
    clear_metric_results,
    record_conversation_results,
    record_turn_results,
)
from tests.backend.fixtures.rls import scope_to_project
from tests.backend.routes.test_annotations import _create_annotation


def _section(**metrics):
    return {
        "execution_time": 1.0,
        "metrics": {name: {"is_successful": passed} for name, passed in metrics.items()},
    }


def _roots(db, span):
    return (
        db.query(models.Trace)
        .filter(models.Trace.trace_id == span.trace_id, models.Trace.parent_span_id.is_(None))
        .order_by(models.Trace.start_time)
        .all()
    )


def _turn(db, span, merge=False, **metrics):
    scope_to_project(db, span.project_id)
    record_turn_results(db, span, _section(**metrics), [], merge=merge)


def _conversation(db, span, merge=False, **metrics):
    scope_to_project(db, span.project_id)
    record_conversation_results(db, span, _section(**metrics), [], merge=merge)


def _clear(db, span, *names):
    scope_to_project(db, span.project_id)
    return clear_metric_results(db, span.project_id, span.trace_id, names)


def _stored(db, span):
    db.expire_all()
    return db.get(models.Trace, span.id)


def _rows(db, span, name):
    return (
        db.query(models.MetricResult)
        .filter(
            models.MetricResult.trace_id == span.trace_id,
            models.MetricResult.metric_name == name,
        )
        .all()
    )


@pytest.mark.integration
class TestReScoringSomeMetrics:
    def test_the_other_metrics_stay(self, test_db, first_root):
        _turn(test_db, first_root, Fast=True, Tone=True)

        roots = _clear(test_db, first_root, "Fast")
        assert [root.id for root in roots] == [root.id for root in _roots(test_db, first_root)]
        _turn(test_db, first_root, merge=True, Fast=False)

        stored = _stored(test_db, first_root)
        assert stored.trace_metrics["turn_metrics"]["metrics"] == {
            "Fast": {"is_successful": False},
            "Tone": {"is_successful": True},
        }
        assert stored.verdict == Verdict.FAIL.value
        assert len(_rows(test_db, first_root, "Tone")) == 1
        assert [row.is_successful for row in _rows(test_db, first_root, "Fast")] == [False]

    def test_a_metric_moved_to_the_conversation_leaves_no_turn_result(self, test_db, first_root):
        first, later = _roots(test_db, first_root)
        _turn(test_db, first, Goal=True, Tone=True)
        _turn(test_db, later, Goal=True)

        _clear(test_db, first_root, "Goal")
        _conversation(test_db, first, merge=True, Goal=False)

        assert "Goal" not in _stored(test_db, first).trace_metrics["turn_metrics"]["metrics"]
        # A turn left with no result goes back to not evaluated.
        later = _stored(test_db, later)
        assert "turn_metrics" not in (later.trace_metrics or {})
        assert (later.execution, later.verdict) == (Execution.NOT_RUN.value, None)
        assert [row.subject_span_id for row in _rows(test_db, first_root, "Goal")] == [None]
        assert _stored(test_db, first).verdict == Verdict.FAIL.value

    def test_a_reviewers_metric_verdict_stays(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        _, fail_status = statuses
        _conversation(test_db, first_root, Goal=True, Tone=True)
        _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "metric", "reference": "Goal"},
        )

        _clear(test_db, first_root, "Goal")
        _conversation(test_db, first_root, merge=True, Goal=True)

        goal = _stored(test_db, first_root).trace_metrics["conversation_metrics"]["metrics"]["Goal"]
        assert goal["is_successful"] is False
        assert goal["override"]["original_value"] is True
        [row] = [r for r in _rows(test_db, first_root, "Goal") if r.level == "metric"]
        assert (row.is_successful, row.automated_success, row.has_override) == (
            False,
            True,
            True,
        )

    def test_another_projects_trace_is_left_alone(
        self, test_db, first_root, test_organization, authenticated_user
    ):
        from tests.backend.routes.test_annotations import _project_scope
        from tests.backend.routes.test_annotations_by_trace_id import _span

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
            _turn(test_db, twin, Fast=True)

        _clear(test_db, first_root, "Fast")

        with _project_scope(test_db, test_organization.id, authenticated_user.id, other.id):
            scope_to_project(test_db, other.id)
            assert _stored(test_db, twin).trace_metrics["turn_metrics"]["metrics"] == {
                "Fast": {"is_successful": True}
            }
