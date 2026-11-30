"""Storing a production evaluation's results and settling the span's verdict.

The verdict comes from what the span stores, whichever evaluation wrote last.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.services.telemetry.evaluation_results import (
    record_conversation_results,
    record_turn_results,
)
from tests.backend.fixtures.rls import scope_to_project
from tests.backend.routes.test_annotations import _project_scope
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


def _stored(test_db, span):
    test_db.expire_all()
    return test_db.get(models.Trace, span.id)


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
