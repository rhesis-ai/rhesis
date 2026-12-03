"""Storing a production evaluation's results and settling the span's verdict.

The verdict comes from what the span stores, whichever evaluation wrote last, and a
reviewer's metric overrides and whole-trace verdict stay through a re-evaluation.
"""

import pytest
from fastapi.testclient import TestClient

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricResultLevel
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.services.telemetry.evaluation_results import (
    record_conversation_results,
    record_turn_results,
)
from rhesis.backend.app.services.telemetry.span_metrics import span_trace_metrics
from rhesis.backend.app.utils.crud_utils import get_or_create_status
from tests.backend.fixtures.rls import scope_to_project
from tests.backend.routes.test_annotations import _create_annotation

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


def _metrics(test_db, span):
    """What the span serves as ``trace_metrics``, read from its rows and annotations."""
    scope_to_project(test_db, span.project_id)
    return span_trace_metrics(test_db, _stored(test_db, span))


def _goal(test_db, span):
    return _metrics(test_db, span)["conversation_metrics"]["metrics"][GOAL]


@pytest.mark.integration
class TestTheVerdictComesFromBothSections:
    def test_a_conversation_after_the_turn(self, test_db, first_root):
        _judge_turn(test_db, first_root, _turn(True))
        _judge_conversation(test_db, first_root, _results(False))

        assert set(_metrics(test_db, first_root)) == {"turn_metrics", "conversation_metrics"}
        assert _stored(test_db, first_root).verdict == Verdict.FAIL.value

    def test_a_turn_after_the_conversation(self, test_db, first_root):
        """The turn used to set the first root's verdict from its own results alone."""
        _judge_conversation(test_db, first_root, _results(False))
        _judge_turn(test_db, first_root, _turn(True))

        assert set(_metrics(test_db, first_root)) == {"turn_metrics", "conversation_metrics"}
        assert _stored(test_db, first_root).verdict == Verdict.FAIL.value

    def test_a_conversation_on_a_later_root_writes_nothing(self, test_db, first_root):
        later = (
            test_db.query(models.Trace)
            .filter(models.Trace.trace_id == first_root.trace_id, models.Trace.id != first_root.id)
            .one()
        )

        with pytest.raises(ValueError, match="not the first root"):
            _judge_conversation(test_db, later, _results(False))
        test_db.rollback()

        assert _metrics(test_db, later) == {}
        rows = test_db.query(models.MetricResult).filter(
            models.MetricResult.trace_id == first_root.trace_id
        )
        assert rows.count() == 0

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

        assert _metrics(test_db, first_root)["turn_overrides"]["1"]["success"] is False
        assert _stored(test_db, first_root).verdict == Verdict.FAIL.value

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


@pytest.fixture
def verdict_statuses(test_db, test_organization, first_root):
    """The org's TestResult Pass and Fail, the statuses a trace's verdict uses, so an
    annotation that agrees with the automated verdict names the same status row."""
    return tuple(
        get_or_create_status(test_db, name, "TestResult", organization_id=str(test_organization.id))
        for name in ("Pass", "Fail")
    )


@pytest.mark.integration
class TestTheAutomatedVerdictReviewersAreComparedWith:
    """``original_status_id`` holds the verdict from the judges' values alone, so
    ``matches_annotation`` keeps showing a reviewer's disagreement."""

    def _overridden_and_disputed(self, client, test_db, first_root, statuses):
        _, fail_status = statuses
        _judge_conversation(test_db, first_root, _results(True))
        _create_annotation(
            client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "metric", "reference": GOAL},
        )
        _create_annotation(client, "Trace", first_root.id, fail_status.id, target={"type": "trace"})
        stored = _stored(test_db, first_root)
        assert stored.original_status.name == "Pass"
        assert stored.matches_annotation is False

    def test_re_evaluation_keeps_the_disagreement(
        self, authenticated_client: TestClient, test_db, first_root, verdict_statuses
    ):
        self._overridden_and_disputed(authenticated_client, test_db, first_root, verdict_statuses)

        _judge_conversation(test_db, first_root, _results(True, score=0.8))

        stored = _stored(test_db, first_root)
        assert stored.verdict == Verdict.FAIL.value
        assert stored.original_status.name == "Pass"
        assert stored.matches_annotation is False

    def test_a_turn_annotation_keeps_the_disagreement(
        self, authenticated_client: TestClient, test_db, first_root, verdict_statuses
    ):
        _, fail_status = verdict_statuses
        self._overridden_and_disputed(authenticated_client, test_db, first_root, verdict_statuses)

        _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            fail_status.id,
            target={"type": "turn", "reference": "Turn 1"},
        )

        stored = _stored(test_db, first_root)
        assert stored.original_status.name == "Pass"
        assert stored.matches_annotation is False

    def test_it_follows_the_judges_without_a_trace_verdict(
        self, authenticated_client: TestClient, test_db, first_root, verdict_statuses
    ):
        pass_status, _ = verdict_statuses
        _judge_conversation(test_db, first_root, _results(True))
        _create_annotation(
            authenticated_client,
            "Trace",
            first_root.id,
            pass_status.id,
            target={"type": "metric", "reference": GOAL},
        )
        assert _stored(test_db, first_root).original_status.name == "Pass"

        _judge_conversation(test_db, first_root, _results(False))

        stored = _stored(test_db, first_root)
        # The reviewer's Pass still decides; the judge now says Fail.
        assert stored.verdict == Verdict.PASS.value
        assert stored.original_status.name == "Fail"

    def test_an_agreeing_trace_verdict_matches(
        self, authenticated_client: TestClient, test_db, first_root, verdict_statuses
    ):
        pass_status, _ = verdict_statuses
        _judge_conversation(test_db, first_root, _results(True))
        _create_annotation(
            authenticated_client, "Trace", first_root.id, pass_status.id, target={"type": "trace"}
        )

        _judge_conversation(test_db, first_root, _results(True, score=0.5))

        assert _stored(test_db, first_root).matches_annotation is True
