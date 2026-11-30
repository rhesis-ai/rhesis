"""Storing a production evaluation's results and settling the span's verdict.

The verdict comes from what the span stores, whichever evaluation wrote last, and a
reviewer's metric overrides and whole-trace verdict stay through a re-evaluation.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricResultLevel
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.services.telemetry.evaluation_results import (
    record_conversation_results,
    record_turn_results,
)
from tests.backend.fixtures.rls import scope_to_project
from tests.backend.routes.test_annotations import (
    _create_annotation,
    _ensure_pass_fail_statuses,
    _project_scope,
)
from tests.backend.routes.test_annotations_by_trace_id import _span

GOAL = "Goal"


def _results(passed, **extra):
    return {"execution_time": 1.0, "metrics": {GOAL: {"is_successful": passed, **extra}}}


def _turn(passed):
    return {"execution_time": 1.0, "metrics": {"Fast": {"is_successful": passed}}}


def _judge_turn(db, span, results):
    # A client request or a commit can leave the test session off the project.
    scope_to_project(db, span.project_id)
    record_turn_results(db, span, results, [])


def _judge_conversation(db, span, results):
    scope_to_project(db, span.project_id)
    record_conversation_results(db, span, results, [])


@pytest.fixture
def first_root(test_db, test_organization, authenticated_user, db_project):
    """A two-turn conversation's first root, with the session scoped to its project."""
    with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
        scope_to_project(test_db, db_project.id)
        trace_id = uuid.uuid4().hex
        start = datetime.now(timezone.utc)
        first = _span(db_project.id, test_organization.id, trace_id=trace_id, start=start)
        later = _span(
            db_project.id, test_organization.id, trace_id=trace_id, start=start + timedelta(1)
        )
        test_db.add_all([first, later])
        test_db.commit()
        yield first


@pytest.fixture
def statuses(test_db, test_organization, test_type_lookup, db_user):
    return _ensure_pass_fail_statuses(test_db, test_organization, test_type_lookup, db_user)


def _stored(test_db, span):
    test_db.expire_all()
    return test_db.get(models.Trace, span.id)


def _goal_row(test_db, span):
    return (
        test_db.query(models.MetricResult)
        .filter(
            models.MetricResult.trace_id == span.trace_id,
            models.MetricResult.metric_name == GOAL,
            models.MetricResult.level == MetricResultLevel.METRIC.value,
        )
        .one()
    )


def _goal(test_db, span):
    return _stored(test_db, span).trace_metrics["conversation_metrics"]["metrics"][GOAL]


@pytest.mark.integration
class TestTheVerdictComesFromBothSections:
    def test_a_conversation_after_the_turn(self, test_db, first_root):
        _judge_turn(test_db, first_root, _turn(True))
        _judge_conversation(test_db, first_root, _results(False))

        stored = _stored(test_db, first_root)
        assert set(stored.trace_metrics) == {"turn_metrics", "conversation_metrics"}
        assert stored.verdict == Verdict.FAIL.value

    def test_a_turn_after_the_conversation(self, test_db, first_root):
        """The turn used to set the first root's verdict from its own results alone."""
        _judge_conversation(test_db, first_root, _results(False))
        _judge_turn(test_db, first_root, _turn(True))

        stored = _stored(test_db, first_root)
        assert set(stored.trace_metrics) == {"turn_metrics", "conversation_metrics"}
        assert stored.verdict == Verdict.FAIL.value

    def test_an_evaluation_with_no_metric_is_an_error(self, test_db, first_root):
        _judge_turn(test_db, first_root, {"execution_time": 1.0, "metrics": {}})

        stored = _stored(test_db, first_root)
        assert (stored.execution, stored.verdict) == (Execution.ERROR.value, None)
        assert stored.trace_metrics_status.name == "Error"


@pytest.mark.integration
class TestReviewerInputSurvivesReEvaluation:
    def test_a_metric_override_stays_over_the_new_automated_value(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        pass_status, fail_status = statuses
        _judge_conversation(test_db, first_root, _results(True))
        annotation = _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "metric", "reference": GOAL},
        )

        _judge_conversation(test_db, first_root, _results(True, score=0.7))

        goal = _goal(test_db, first_root)
        assert goal["is_successful"] is False
        assert goal["score"] == 0.7
        assert goal["override"]["original_value"] is True
        assert goal["override"]["annotation_id"] == annotation["id"]
        assert _stored(test_db, first_root).verdict == Verdict.FAIL.value
        row = _goal_row(test_db, first_root)
        assert (row.is_successful, row.automated_success, row.has_override) == (
            False,
            True,
            True,
        )

    def test_the_automated_value_updates_under_the_override(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        _, fail_status = statuses
        _judge_conversation(test_db, first_root, _results(True))
        _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "metric", "reference": GOAL},
        )

        # The judge now agrees with the reviewer: nothing to override.
        _judge_conversation(test_db, first_root, _results(False))
        goal = _goal(test_db, first_root)
        assert (goal["is_successful"], "override" in goal) == (False, False)
        row = _goal_row(test_db, first_root)
        assert (row.automated_success, row.has_override) == (False, False)

        # It disagrees again, and the reviewer's verdict is still there.
        _judge_conversation(test_db, first_root, _results(True))
        goal = _goal(test_db, first_root)
        assert goal["is_successful"] is False
        assert goal["override"]["original_value"] is True

    def test_a_whole_trace_verdict_stays(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        pass_status, fail_status = statuses
        _judge_conversation(test_db, first_root, _results(True))
        _create_annotation(
            authenticated_client, "Trace", first_root.id, fail_status.id, target={"type": "trace"}
        )

        _judge_conversation(test_db, first_root, _results(True, score=0.9))

        stored = _stored(test_db, first_root)
        assert stored.verdict == Verdict.FAIL.value
        assert stored.trace_metrics_status_id == fail_status.id
        # What the reviewer overrode is the new automated verdict.
        assert stored.original_status.name == pass_status.name
        assert _goal(test_db, first_root)["score"] == 0.9

    def test_a_turn_verdict_stays(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        _, fail_status = statuses
        _judge_turn(test_db, first_root, _turn(True))
        _judge_conversation(test_db, first_root, _results(True))
        _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "turn", "reference": "Turn 1"},
        )

        _judge_conversation(test_db, first_root, _results(True))

        stored = _stored(test_db, first_root)
        assert stored.trace_metrics["turn_overrides"]["1"]["success"] is False
        assert stored.verdict == Verdict.FAIL.value

    def test_a_deleted_annotation_no_longer_applies(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        _, fail_status = statuses
        _judge_conversation(test_db, first_root, _results(True))
        annotation = _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "metric", "reference": GOAL},
        )
        assert authenticated_client.delete(f"/annotations/{annotation['id']}").status_code == 200

        _judge_conversation(test_db, first_root, _results(True))

        goal = _goal(test_db, first_root)
        assert (goal["is_successful"], "override" in goal) == (True, False)
        assert _stored(test_db, first_root).verdict == Verdict.PASS.value


@pytest.mark.integration
class TestPartAnnotationsKeepTheTraceVerdict:
    """A metric or turn annotation recalculates the verdict; a live verdict on the whole
    trace stays on top, as it does through a re-evaluation."""

    def _failed_but_passed_by_a_reviewer(self, client, test_db, first_root, statuses):
        pass_status, _ = statuses
        _judge_conversation(test_db, first_root, _results(False))
        _create_annotation(client, "Trace", first_root.id, pass_status.id, target={"type": "trace"})
        assert _stored(test_db, first_root).verdict == Verdict.PASS.value

    def test_a_metric_annotation_keeps_it(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        _, fail_status = statuses
        self._failed_but_passed_by_a_reviewer(authenticated_client, test_db, first_root, statuses)

        metric = _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "metric", "reference": GOAL},
        )

        stored = _stored(test_db, first_root)
        assert stored.verdict == Verdict.PASS.value
        assert stored.original_status.name == fail_status.name

        assert authenticated_client.delete(f"/annotations/{metric['id']}").status_code == 200
        assert _stored(test_db, first_root).verdict == Verdict.PASS.value

    def test_a_turn_annotation_keeps_it(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        _, fail_status = statuses
        self._failed_but_passed_by_a_reviewer(authenticated_client, test_db, first_root, statuses)

        _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "turn", "reference": "Turn 1"},
        )

        stored = _stored(test_db, first_root)
        assert stored.verdict == Verdict.PASS.value
        assert stored.original_status.name == fail_status.name

    def test_without_it_the_part_annotation_decides(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        pass_status, _ = statuses
        _judge_conversation(test_db, first_root, _results(False))

        _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            pass_status.id,
            target={"type": "metric", "reference": GOAL},
        )

        assert _stored(test_db, first_root).verdict == Verdict.PASS.value

    def test_removing_it_brings_back_the_automated_verdict(
        self, authenticated_client: TestClient, test_db, first_root, statuses
    ):
        pass_status, _ = statuses
        _judge_conversation(test_db, first_root, _results(False))
        trace = _create_annotation(
            authenticated_client, "Trace", first_root.id, pass_status.id, target={"type": "trace"}
        )

        assert authenticated_client.delete(f"/annotations/{trace['id']}").status_code == 200

        assert _stored(test_db, first_root).verdict == Verdict.FAIL.value
