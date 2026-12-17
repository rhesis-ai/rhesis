"""Every write path that decides a test result's outcome, now routed
through the single classifier in app/outcomes.py. Built up across the
migration of each of the seven duplicated implementations documented in
playground/outcome-model/inventory.md section 4.1 -- each covers the
outcome (execution/verdict columns + the legacy status name) its own
call site actually produces, not the classifier's internal rules (already
pinned in test_outcomes.py).
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import ClassVar

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.utils.crud_utils import get_or_create_status
from rhesis.sdk.spec import ErrorKind, RunError, StopReason
from tests.backend.fixtures.metric_results import store_test_metrics
from tests.backend.fixtures.outputs import conversation, failed, reply

_SAVEPOINT_WORDS = ("SAVEPOINT", "RELEASE")


def _mock_annotation(*, target_type, target_reference=None, user_id=None, annotation_id=None):
    ann = type(
        "Annotation",
        (),
        {
            "id": uuid.UUID(annotation_id) if annotation_id else uuid.uuid4(),
            "user_id": user_id,
            "target_type": target_type,
            "target_reference": target_reference,
        },
    )()
    return ann


@pytest.fixture
def outcome_writer_setup(test_db: Session, test_organization, db_user, db_endpoint, db_status):
    """Enough of a real test/config/run to call create_test_result_record
    directly, without dragging in the full execution pipeline.
    """
    org_id = test_organization.id
    user_id = db_user.id

    test_db.flush()

    test_run = models.TestRun(
        name="Outcome Writer Run",
        user_id=user_id,
        organization_id=org_id,
        status_id=db_status.id,
        endpoint_id=db_endpoint.id,
    )
    test_db.add(test_run)
    test_db.flush()

    test = models.Test(user_id=user_id, organization_id=org_id)
    test_db.add(test)
    test_db.flush()
    test_db.commit()

    return {
        "db": test_db,
        "test": test,
        "test_run_id": str(test_run.id),
        "org_id": str(org_id),
        "user_id": str(user_id),
    }


@pytest.mark.unit
class TestCreateTestResultRecordOutcome:
    """jobs/execution/executors/results.py -- the main production writer."""

    def _create(self, setup, metrics_results, output=None):
        from rhesis.backend.jobs.execution.executors.results import create_test_result_record

        result_id = create_test_result_record(
            db=setup["db"],
            test=setup["test"],
            test_run_id=setup["test_run_id"],
            test_id=str(setup["test"].id),
            organization_id=setup["org_id"],
            user_id=setup["user_id"],
            metrics_results=metrics_results,
            output=output or reply("hi"),
        )
        assert result_id is not None
        setup["db"].commit()
        row = setup["db"].query(models.TestResult).filter(models.TestResult.id == result_id).one()
        setup["db"].refresh(row, attribute_names=["status"])
        return row

    def test_saving_reads_nothing_back(self, outcome_writer_setup):
        """Once the status is cached, a result costs its INSERT, the span link UPDATE, which
        returns its trace, and the INSERT of its metric_result rows: a new result has none to
        replace. The metric ids come stamped on the results, so none is looked up by name."""
        from sqlalchemy import event

        from rhesis.backend.jobs.execution.executors.results import create_test_result_record

        setup = outcome_writer_setup
        self._create(setup, {"Accuracy": {"is_successful": True}})
        statements = []

        def record(conn, cursor, statement, *args):
            if "set_config" not in statement:
                # A savepoint's name changes from run to run; its kind is what matters.
                words = statement.split()
                statements.append(words[0] if words[0] in _SAVEPOINT_WORDS else " ".join(words[:3]))

        engine = setup["db"].get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            create_test_result_record(
                db=setup["db"],
                test=setup["test"],
                test_run_id=setup["test_run_id"],
                test_id=str(setup["test"].id),
                organization_id=setup["org_id"],
                user_id=setup["user_id"],
                metrics_results={"Accuracy": {"is_successful": True}},
                output=reply("hi"),
            )
        finally:
            event.remove(engine, "before_cursor_execute", record)

        assert statements == [
            "INSERT INTO test_result",
            "UPDATE trace SET",
            "INSERT INTO metric_result",
        ], statements

    def test_all_metrics_passed(self, outcome_writer_setup):
        row = self._create(outcome_writer_setup, {"Accuracy": {"is_successful": True}})
        assert (row.execution, row.verdict) == ("ok", "pass")
        assert row.status.name == "Pass"

    def test_a_metric_failed(self, outcome_writer_setup):
        row = self._create(outcome_writer_setup, {"Accuracy": {"is_successful": False}})
        assert (row.execution, row.verdict) == ("ok", "fail")
        assert row.status.name == "Fail"

    def test_no_metrics(self, outcome_writer_setup):
        row = self._create(outcome_writer_setup, {})
        assert (row.execution, row.verdict) == ("error", None)
        assert row.status.name == "Error"

    def _set_plan(self, setup, applies):
        test_id = str(setup["test"].id)
        run = (
            setup["db"]
            .query(models.TestRun)
            .filter(models.TestRun.id == uuid.UUID(setup["test_run_id"]))
            .one()
        )
        run.attributes = {"metric_plan": {"test_order": [test_id], "applies": applies}}
        setup["db"].commit()

    def test_no_metric_planned_for_the_test_is_inconclusive_not_error(self, outcome_writer_setup):
        # Its requirement had no metrics at dispatch: the endpoint answered
        # fine, nothing was meant to judge it -- a setup gap, not a failure.
        self._set_plan(outcome_writer_setup, applies={})
        row = self._create(outcome_writer_setup, {})
        assert (row.execution, row.verdict) == ("ok", "inconclusive")
        assert row.status.name == "Inconclusive"

    def test_planned_metrics_that_never_came_back_stay_error(self, outcome_writer_setup):
        test_id = str(outcome_writer_setup["test"].id)
        self._set_plan(outcome_writer_setup, applies={test_id: ["m"]})
        row = self._create(outcome_writer_setup, {})
        assert (row.execution, row.verdict) == ("error", None)

    def test_a_plan_from_before_applies_is_still_read(self, outcome_writer_setup):
        test_id = str(outcome_writer_setup["test"].id)
        run = (
            outcome_writer_setup["db"]
            .query(models.TestRun)
            .filter(models.TestRun.id == uuid.UUID(outcome_writer_setup["test_run_id"]))
            .one()
        )
        run.attributes = {"metric_plan": {"test_order": [test_id], "cell_keys": {}}}
        outcome_writer_setup["db"].commit()
        row = self._create(outcome_writer_setup, {})
        assert (row.execution, row.verdict) == ("ok", "inconclusive")

    def test_endpoint_failure_stays_error_even_with_no_metric_planned(self, outcome_writer_setup):
        self._set_plan(outcome_writer_setup, applies={})
        row = self._create(
            outcome_writer_setup,
            {},
            output=reply({"error": "boom", "error_type": "sdk_timeout"}),
        )
        assert (row.execution, row.verdict) == ("error", None)

    def test_pipeline_error_output_stays_error_even_with_no_metric_planned(
        self, outcome_writer_setup
    ):
        # An unusable multi-turn contract: no error_type, so not an endpoint
        # failure, but the conversation never ran.
        self._set_plan(outcome_writer_setup, applies={})
        row = self._create(
            outcome_writer_setup,
            {},
            output=failed("could not be interpreted"),
        )
        assert (row.execution, row.verdict) == ("error", None)

    def test_conversation_penelope_stopped_early_is_error_despite_passing_metrics(
        self, outcome_writer_setup
    ):
        # #3014: the goal metric scored the partial transcript as a pass.
        row = self._create(
            outcome_writer_setup,
            {"Goal Achievement": {"is_successful": True}},
            output=_stopped_early(),
        )
        assert (row.execution, row.verdict) == ("error", None)
        assert _stored(outcome_writer_setup["db"], row) == {}

    def test_single_turn_output_with_its_own_status_field_is_still_scored(
        self, outcome_writer_setup
    ):
        # The endpoint's own JSON may say "status": "error"; that isn't a Penelope trace.
        row = self._create(
            outcome_writer_setup,
            {"Accuracy": {"is_successful": True}},
            output=reply({"output": "hi", "status": "error"}),
        )
        assert (row.execution, row.verdict) == ("ok", "pass")

    def test_http_error_beats_present_metrics(self, outcome_writer_setup):
        """The HTTP-error branch is the whole reason this writer's copy of
        the rule was more careful than the other six -- a stale metrics
        dict must never paper over an endpoint that never answered.
        """
        row = self._create(
            outcome_writer_setup,
            {"Accuracy": {"is_successful": True}},
            output=reply({"output": "Internal error", "status_code": 500, "error": True}),
        )
        assert (row.execution, row.verdict) == ("error", None)
        assert row.status.name == "Error"
        # The stale metrics were dropped, not merely ignored for status.
        assert _stored(outcome_writer_setup["db"], row) == {}

    def test_inconclusive_metric_gets_its_own_status(self, outcome_writer_setup):
        """Previously collapsed to Fail via the old `.get('is_successful',
        False)` default -- now a distinct, correctly-labelled outcome.
        """
        row = self._create(outcome_writer_setup, {"Accuracy": {"is_successful": None}})
        assert (row.execution, row.verdict) == ("ok", "inconclusive")
        assert row.status.name == "Inconclusive"

    def test_crashed_metric_is_error_not_fail(self, outcome_writer_setup):
        """Bug 5: a metric that crashed while evaluating must not be
        indistinguishable from one that legitimately failed.
        """
        row = self._create(
            outcome_writer_setup,
            {"Accuracy": {"is_successful": False, "error": "judge model timeout"}},
        )
        assert (row.execution, row.verdict) == ("error", None)
        assert row.status.name == "Error"

    def test_reuses_the_inconclusive_status_across_orgs_without_duplicating(
        self, outcome_writer_setup
    ):
        """get_or_create_status must find the seeded 'Inconclusive' status
        rather than create a second row for the same org -- this is
        exactly the kind of duplicate the missing unique constraint would
        otherwise allow (inventory.md section 5).
        """
        db = outcome_writer_setup["db"]
        before = get_or_create_status(
            db, "Inconclusive", "TestResult", organization_id=outcome_writer_setup["org_id"]
        )
        row = self._create(outcome_writer_setup, {"Accuracy": {"is_successful": None}})
        assert row.status_id == before.id


@pytest.mark.unit
class TestTestResultRouterOutcome:
    """routers/test_result.py's create/update -- the only write paths that
    let a caller supply status_id directly with no metrics attached at all,
    which is why execution_verdict_from_status_name exists.
    """

    def _base_result(self, setup):
        from rhesis.backend.app import schemas

        return schemas.TestResultCreate(
            test_run_id=setup["test_run_id"],
            test_id=str(setup["test"].id),
            user_id=setup["user_id"],
            organization_id=setup["org_id"],
        )

    def test_create_derives_from_metrics_when_no_status_given(self, outcome_writer_setup):
        from rhesis.backend.app.routers.test_result import create_test_result

        payload = self._base_result(outcome_writer_setup)
        payload.test_metrics = {"metrics": {"Accuracy": {"is_successful": True}}}

        row = create_test_result(
            test_result=payload,
            db=outcome_writer_setup["db"],
            tenant_context=(outcome_writer_setup["org_id"], outcome_writer_setup["user_id"]),
            current_user=type("U", (), {"id": outcome_writer_setup["user_id"]})(),
        )
        outcome_writer_setup["db"].commit()
        assert (row.execution, row.verdict) == ("ok", "pass")

    def test_create_derives_from_explicit_status_id_with_no_metrics(self, outcome_writer_setup):
        """A caller (e.g. a bulk import) supplies status_id directly --
        execution/verdict must still end up populated, from the status
        name it points to, not left at the 'not_run' default.
        """
        from rhesis.backend.app.routers.test_result import create_test_result

        fail_status = get_or_create_status(
            outcome_writer_setup["db"],
            "Fail",
            "TestResult",
            organization_id=outcome_writer_setup["org_id"],
        )
        payload = self._base_result(outcome_writer_setup)
        payload.status_id = fail_status.id

        row = create_test_result(
            test_result=payload,
            db=outcome_writer_setup["db"],
            tenant_context=(outcome_writer_setup["org_id"], outcome_writer_setup["user_id"]),
            current_user=type("U", (), {"id": outcome_writer_setup["user_id"]})(),
        )
        outcome_writer_setup["db"].commit()
        assert (row.execution, row.verdict) == ("ok", "fail")

    def test_update_derives_from_new_status_id(self, outcome_writer_setup):
        from unittest.mock import patch

        from rhesis.backend.app import schemas
        from rhesis.backend.app.routers.test_result import create_test_result, update_test_result

        payload = self._base_result(outcome_writer_setup)
        payload.test_metrics = {"metrics": {"Accuracy": {"is_successful": True}}}
        current_user = type("U", (), {"id": outcome_writer_setup["user_id"]})()
        row = create_test_result(
            test_result=payload,
            db=outcome_writer_setup["db"],
            tenant_context=(outcome_writer_setup["org_id"], outcome_writer_setup["user_id"]),
            current_user=current_user,
        )
        outcome_writer_setup["db"].commit()
        assert (row.execution, row.verdict) == ("ok", "pass")

        error_status = get_or_create_status(
            outcome_writer_setup["db"],
            "Error",
            "TestResult",
            organization_id=outcome_writer_setup["org_id"],
        )
        update_payload = schemas.TestResultUpdate(status_id=error_status.id)

        class _Request:
            headers: ClassVar[dict] = {}
            url = type("U", (), {"path": "/test_results/x"})()

        with patch("rhesis.backend.app.routers.test_result.require_object"):
            updated = update_test_result(
                test_result_id=row.id,
                test_result=update_payload,
                request=_Request(),
                db=outcome_writer_setup["db"],
                tenant_context=(outcome_writer_setup["org_id"], outcome_writer_setup["user_id"]),
                current_user=current_user,
            )
        outcome_writer_setup["db"].commit()
        outcome_writer_setup["db"].refresh(updated)
        assert (updated.execution, updated.verdict) == ("error", None)


def _stopped_early():
    """Penelope ended the conversation on an error after one turn."""
    stopped = RunError(kind=ErrorKind.SIMULATION, message="Workflow validation blocked it.")
    return conversation([("Hi", "Hello")], StopReason.ERROR, error=stopped)


def _stored(db, row):
    """The result's stored metrics dict, read back from its rows."""
    from rhesis.backend.app.crud.metric_result import SubjectKey
    from rhesis.backend.app.services.metric_results import subject_entries

    return subject_entries(db, SubjectKey.for_test_result(row.id))


def _plan_no_metrics_for(db, setup):
    """The run's dispatch-time plan gives the test no metric."""
    run = (
        db.query(models.TestRun).filter(models.TestRun.id == uuid.UUID(setup["test_run_id"])).one()
    )
    test_id = str(setup["test"].id)
    run.attributes = {"metric_plan": {"test_order": [test_id], "applies": {}}}


@pytest.fixture
def annotated_result(outcome_writer_setup):
    """A real, ORM-attached TestResult with both a metric and a turn to
    annotate -- annotation_override's functions call
    Session.object_session(db_test_result) internally, so a plain stub
    object can't exercise the parts that actually touch the database.
    """
    db = outcome_writer_setup["db"]
    row = models.TestResult(
        test_run_id=outcome_writer_setup["test_run_id"],
        test_id=outcome_writer_setup["test"].id,
        organization_id=outcome_writer_setup["org_id"],
        user_id=outcome_writer_setup["user_id"],
        execution="ok",
        verdict="pass",
        test_output=conversation([("Hi", "Hello")]).dumped(),
    )
    db.add(row)
    store_test_metrics(db, row, {"metrics": {"Accuracy": {"is_successful": True}}})
    db.commit()
    db.refresh(row)
    return row


def _turn_annotation(row, verdict, turn="Turn 1"):
    """A reviewer's verdict on one turn, stored as the annotation it is."""
    db = Session.object_session(row)
    status = get_or_create_status(
        db, verdict, "TestResult", organization_id=str(row.organization_id)
    )
    annotation = models.Annotation(
        entity_type="TestResult",
        entity_id=row.id,
        target_type="turn",
        target_reference=turn,
        status_id=status.id,
        organization_id=row.organization_id,
        user_id=row.user_id,
    )
    db.add(annotation)
    db.flush()
    return annotation


@pytest.mark.unit
class TestRecalculateOverallStatusFoldsInTurns:
    """A turn annotation is the reviewer's verdict on that turn, as on a trace: the overall
    status is recalculated from the metric rows and the latest turn annotations."""

    def test_turn_override_can_flip_an_otherwise_passing_result_to_fail(self, annotated_result):
        from rhesis.backend.app.services.annotation_override.test_result import apply_override

        annotation = _turn_annotation(annotated_result, "Fail")
        apply_override(annotated_result, annotation, {"name": "Fail"})

        assert (annotated_result.execution, annotated_result.verdict) == ("ok", "fail")
        # The verdict is the annotation; the stored output is left as it ran.
        assert "success" not in annotated_result.test_output["turns"][0]

    def test_turn_override_agreeing_with_metrics_stays_passed(self, annotated_result):
        from rhesis.backend.app.services.annotation_override.test_result import apply_override

        annotation = _turn_annotation(annotated_result, "Pass")
        apply_override(annotated_result, annotation, {"name": "Pass"})

        assert (annotated_result.execution, annotated_result.verdict) == ("ok", "pass")

    def test_the_latest_annotation_on_a_turn_wins(self, annotated_result):
        from rhesis.backend.app.services.annotation_override.test_result import (
            recalculate_overall_status,
            turn_verdicts,
        )

        db = Session.object_session(annotated_result)
        earlier = _turn_annotation(annotated_result, "Fail")
        # One test transaction gives both the same now(); the reviewer's change came later.
        earlier.updated_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        _turn_annotation(annotated_result, "Pass")
        db.commit()

        assert turn_verdicts(db, annotated_result) == {"Turn 1": True}
        recalculate_overall_status(annotated_result)
        assert annotated_result.verdict == "pass"

    def test_deleting_the_failing_annotation_restores_the_pass(self, annotated_result):
        from rhesis.backend.app.services.annotation_override.test_result import (
            apply_override,
            revert_override,
        )

        db = Session.object_session(annotated_result)
        annotation = _turn_annotation(annotated_result, "Fail")
        apply_override(annotated_result, annotation, {"name": "Fail"})
        assert annotated_result.verdict == "fail"

        revert_override(db, annotated_result, "turn", "Turn 1", str(annotation.id), None)

        assert (annotated_result.execution, annotated_result.verdict) == ("ok", "pass")


@pytest.mark.unit
class TestAnnotatedResultCanLeaveError:
    """Bug 4: recalculate_overall_status could only ever emit Pass/Fail, so
    a human annotation on a result that started Error promoted it permanently
    -- there was no way back, and no way to represent "a human actively
    annotated this crashed metric" versus "the platform never judged it".
    """

    def test_overriding_a_crashed_metric_produces_a_real_verdict(self, outcome_writer_setup):
        from rhesis.backend.app.services.annotation_override.test_result import apply_override

        db = outcome_writer_setup["db"]
        row = models.TestResult(
            test_run_id=outcome_writer_setup["test_run_id"],
            test_id=outcome_writer_setup["test"].id,
            organization_id=outcome_writer_setup["org_id"],
            user_id=outcome_writer_setup["user_id"],
            execution="error",
            verdict=None,
        )
        db.add(row)
        crashed = {"Accuracy": {"is_successful": False, "error": "judge timeout"}}
        store_test_metrics(db, row, {"metrics": crashed})
        db.commit()
        db.refresh(row)

        annotation = _mock_annotation(
            target_type="metric",
            target_reference="Accuracy",
            user_id=row.user_id,
        )
        apply_override(row, annotation, {"name": "Pass"})

        # The annotated result left Error -- previously impossible.
        assert (row.execution, row.verdict) == ("ok", "pass")
        metric = _stored(db, row)["Accuracy"]
        # The crash marker moved into the override record rather than
        # lingering on the metric to keep re-triggering ERROR.
        assert "error" not in metric
        assert metric["override"]["original_error"] == "judge timeout"

        db.refresh(row, attribute_names=["status"])
        assert row.status.name == "Pass"

    def test_deleting_that_annotation_restores_the_error(self, outcome_writer_setup):
        from rhesis.backend.app.services.annotation_override.test_result import (
            apply_override,
            revert_override,
        )

        db = outcome_writer_setup["db"]
        row = models.TestResult(
            test_run_id=outcome_writer_setup["test_run_id"],
            test_id=outcome_writer_setup["test"].id,
            organization_id=outcome_writer_setup["org_id"],
            user_id=outcome_writer_setup["user_id"],
            execution="error",
            verdict=None,
        )
        db.add(row)
        crashed = {"Accuracy": {"is_successful": False, "error": "judge timeout"}}
        store_test_metrics(db, row, {"metrics": crashed})
        db.commit()
        db.refresh(row)

        annotation = _mock_annotation(
            target_type="metric",
            target_reference="Accuracy",
            user_id=row.user_id,
            annotation_id="00000000-0000-0000-0000-000000000002",
        )
        apply_override(row, annotation, {"name": "Pass"})
        assert (row.execution, row.verdict) == ("ok", "pass")

        revert_override(
            db,
            row,
            target_type="metric",
            target_reference="Accuracy",
            deleted_annotation_id=str(annotation.id),
            replacement=None,
        )

        assert (row.execution, row.verdict) == ("error", None)
        metric = _stored(db, row)["Accuracy"]
        assert metric["error"] == "judge timeout"
        assert "override" not in metric


@pytest.mark.unit
class TestNoMetricsAppliedResultCanBeReviewed:
    """A test no metric was meant to judge still has a real response, so a
    reviewer can give it a verdict -- and removing that verdict puts it back
    to Inconclusive, not Error.
    """

    def test_annotate_then_revert(self, outcome_writer_setup):
        from rhesis.backend.app.services.annotation_override.test_result import (
            apply_override,
            revert_override,
        )

        db = outcome_writer_setup["db"]
        row = models.TestResult(
            test_run_id=outcome_writer_setup["test_run_id"],
            test_id=outcome_writer_setup["test"].id,
            organization_id=outcome_writer_setup["org_id"],
            user_id=outcome_writer_setup["user_id"],
            execution="ok",
            verdict="inconclusive",
        )
        db.add(row)
        _plan_no_metrics_for(db, outcome_writer_setup)
        db.commit()
        db.refresh(row)

        annotation = _mock_annotation(target_type="test_result", user_id=row.user_id)
        apply_override(row, annotation, {"name": "Fail"})
        assert (row.execution, row.verdict) == ("ok", "fail")

        revert_override(
            db,
            row,
            target_type="test_result",
            target_reference=None,
            deleted_annotation_id=str(annotation.id),
            replacement=None,
        )
        assert (row.execution, row.verdict) == ("ok", "inconclusive")


@pytest.mark.unit
class TestConversationStoppedEarlyStaysErrorUnderAnnotation:
    """#3014: a turn annotation recomputed the status from the turns alone, which turned a
    conversation Penelope stopped early into a Pass. Only a whole-result annotation sets it.
    """

    @staticmethod
    def _row(setup):
        db = setup["db"]
        row = models.TestResult(
            test_run_id=setup["test_run_id"],
            test_id=setup["test"].id,
            organization_id=setup["org_id"],
            user_id=setup["user_id"],
            execution="error",
            verdict=None,
            test_output=_stopped_early().dumped(),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def test_turn_annotation_keeps_error(self, outcome_writer_setup):
        from rhesis.backend.app.services.annotation_override.test_result import apply_override

        row = self._row(outcome_writer_setup)
        annotation = _turn_annotation(row, "Pass")
        apply_override(row, annotation, {"name": "Pass"})

        assert (row.execution, row.verdict) == ("error", None)

    def test_whole_result_annotation_sets_the_verdict(self, outcome_writer_setup):
        from rhesis.backend.app.services.annotation_override.test_result import apply_override

        row = self._row(outcome_writer_setup)
        annotation = _mock_annotation(target_type="test_result", user_id=row.user_id)
        apply_override(row, annotation, {"name": "Fail"})

        assert (row.execution, row.verdict) == ("ok", "fail")
