"""The status, execution and verdict an evaluation leaves on a span.

They come from the single classifier in app/outcomes.py, through the evaluation's write
path, and the status row is created for an organization that has none yet.
"""

import uuid
from datetime import datetime, timezone

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.outcomes import Execution, Verdict
from tests.backend.fixtures.rls import scope_to_org, scope_to_project
from tests.backend.fixtures.test_setup import create_test_organization
from tests.backend.routes.test_annotations import _project_scope
from tests.backend.routes.test_annotations_by_trace_id import _span
from tests.backend.services.telemetry.test_evaluation_results import _judge_turn, _stored


def _turn(metrics):
    return {"execution_time": 1.0, "metrics": metrics}


@pytest.mark.integration
class TestOutcome:
    @pytest.mark.parametrize(
        "metrics,execution,verdict,status",
        [
            ({"a": {"is_successful": True}, "b": {"is_successful": True}}, "ok", "pass", "Pass"),
            ({"a": {"is_successful": True}, "b": {"is_successful": False}}, "ok", "fail", "Fail"),
            ({"a": {"is_successful": None}}, "ok", "inconclusive", "Inconclusive"),
            ({"a": {"is_successful": False, "error": "timeout"}}, "error", None, "Error"),
            ({}, "error", None, "Error"),
        ],
        ids=["passed", "failed", "inconclusive", "crashed", "no-metrics"],
    )
    def test_status_execution_and_verdict_agree(
        self, test_db, first_root, metrics, execution, verdict, status
    ):
        _judge_turn(test_db, first_root, _turn(metrics))

        stored = _stored(test_db, first_root)
        assert (stored.execution, stored.verdict) == (execution, verdict)
        assert stored.trace_metrics_status.name == status

    def test_the_same_outcome_gives_the_same_status(self, test_db, first_root):
        _judge_turn(test_db, first_root, _turn({"a": {"is_successful": None}}))
        first = _stored(test_db, first_root).trace_metrics_status_id

        _judge_turn(test_db, first_root, _turn({"b": {"is_successful": None}}))

        assert _stored(test_db, first_root).trace_metrics_status_id == first


@pytest.fixture
def unseeded_root(test_db, authenticated_user):
    """A root span in a fresh organization, which has no statuses yet."""
    org = create_test_organization(test_db, f"Unseeded {uuid.uuid4().hex[:6]}")
    scope_to_org(test_db, org.id)
    project = models.Project(name="Unseeded", organization_id=org.id)
    test_db.add(project)
    test_db.flush()
    with _project_scope(test_db, org.id, authenticated_user.id, project.id):
        scope_to_project(test_db, project.id)
        root = _span(
            project.id, org.id, trace_id=uuid.uuid4().hex, start=datetime.now(timezone.utc)
        )
        test_db.add(root)
        test_db.commit()
        yield org, root


@pytest.mark.integration
class TestMissingStatus:
    def test_is_created_and_committed_once_with_the_result(
        self, test_db, unseeded_root, monkeypatch
    ):
        """The status is created under the span's row lock: creating it must not commit,
        which would release the lock before the verdict is written."""
        org, root = unseeded_root
        assert (
            test_db.query(models.Status)
            .filter(models.Status.organization_id == org.id, models.Status.name == "Inconclusive")
            .first()
            is None
        )
        commits = []
        commit = test_db.commit

        def counted():
            commits.append(1)
            commit()

        monkeypatch.setattr(test_db, "commit", counted)
        _judge_turn(test_db, root, _turn({"a": {"is_successful": None}}))
        monkeypatch.undo()

        assert len(commits) == 1
        stored = _stored(test_db, root)
        assert stored.verdict == Verdict.INCONCLUSIVE.value
        assert stored.execution == Execution.OK.value
        assert stored.trace_metrics_status.name == "Inconclusive"
        assert stored.trace_metrics_status.organization_id == org.id
