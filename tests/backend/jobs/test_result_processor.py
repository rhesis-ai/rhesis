"""Tests for get_test_statistics/get_test_statistics_for_runs -- grouped by
test_result.execution/verdict (the outcome-model source of truth, see
app/outcomes.py) rather than the legacy status name and its synonym lists.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event

from rhesis.backend.app import models
from rhesis.backend.app.crud.test_trials import (
    extra_metric_results,
    extra_results,
    get_trials,
)
from rhesis.backend.app.outcomes import Outcome
from rhesis.backend.jobs.execution.result_processor import (
    TestRunProcessor,
    build_summary_data,
    count_not_applicable_tests,
    get_result_statistics,
    get_test_context,
    get_test_statistics,
    get_test_statistics_for_runs,
)


def _result(db, test_run, test_config, org_id, user_id, execution, verdict):
    result = models.TestResult(
        test_run_id=test_run.id,
        test_configuration_id=test_config.id,
        organization_id=org_id,
        user_id=user_id,
        execution=execution,
        verdict=verdict,
    )
    db.add(result)
    return result


@pytest.mark.unit
class TestGetTestStatistics:
    def test_counts_pass_fail_error_by_execution_verdict(
        self, test_db, test_organization, db_user, db_test_configuration, db_test_run
    ):
        org_id = test_organization.id
        user_id = db_user.id

        for execution, verdict in [
            ("ok", "pass"),
            ("ok", "pass"),
            ("ok", "fail"),
            ("error", None),
            # cancelled buckets with error here for the run status, and is also
            # returned on its own for the pass rate.
            ("cancelled", None),
        ]:
            _result(
                test_db, db_test_run, db_test_configuration, org_id, user_id, execution, verdict
            )
        test_db.commit()

        total, passed, failed, errors, cancelled = get_test_statistics(db_test_run, test_db)

        assert total == 5
        assert passed == 2
        assert failed == 1
        assert errors == 2
        assert cancelled == 1

    def test_only_tests_no_metric_applied_to_are_not_applicable(
        self, test_db, test_organization, db_user, db_test_configuration, db_test_run
    ):
        skipped = {"is_successful": None, "not_applicable": True}
        undecided = {"is_successful": None, "score": 0.4}
        for verdict, metrics in (
            ("inconclusive", {"a": skipped, "b": skipped}),
            ("inconclusive", {"a": skipped, "b": undecided}),
            ("inconclusive", None),
            ("pass", {"a": skipped, "b": {"is_successful": True}}),
        ):
            result = _result(
                test_db,
                db_test_run,
                db_test_configuration,
                test_organization.id,
                db_user.id,
                "ok",
                verdict,
            )
            result.test_metrics = {"metrics": metrics} if metrics else None
        test_db.commit()

        assert count_not_applicable_tests(db_test_run, test_db) == 1

    def test_inconclusive_and_not_run_count_toward_total_but_no_bucket(
        self, test_db, test_organization, db_user, db_test_configuration, db_test_run
    ):
        """Bug this migration fixes: the old status-name classifier had no
        branch for "Inconclusive" and silently counted it as an execution
        error. It must now fall into none of the three buckets while still
        counting toward the total.
        """
        org_id = test_organization.id
        user_id = db_user.id

        _result(test_db, db_test_run, db_test_configuration, org_id, user_id, "ok", "inconclusive")
        _result(test_db, db_test_run, db_test_configuration, org_id, user_id, "not_run", None)
        test_db.commit()

        total, passed, failed, errors, _ = get_test_statistics(db_test_run, test_db)

        assert total == 2
        assert passed == 0
        assert failed == 0
        assert errors == 0

    def test_soft_deleted_results_are_not_counted(
        self, test_db, test_organization, db_user, db_test_configuration, db_test_run
    ):
        """The total query must keep the soft-delete filter that the grouped one has."""
        from datetime import datetime, timezone

        org_id = test_organization.id
        user_id = db_user.id
        _result(test_db, db_test_run, db_test_configuration, org_id, user_id, "ok", "pass")
        deleted = _result(
            test_db, db_test_run, db_test_configuration, org_id, user_id, "ok", "fail"
        )
        deleted.deleted_at = datetime.now(timezone.utc)
        test_db.commit()

        assert get_test_statistics(db_test_run, test_db) == (1, 1, 0, 0, 0)
        stats = get_test_statistics_for_runs(test_db, [db_test_run.id])
        assert stats[str(db_test_run.id)] == {
            "total": 1,
            "passed": 1,
            "failed": 0,
            "errors": 0,
            "cancelled": 0,
        }


@pytest.mark.unit
class TestGetTestStatisticsForRuns:
    def test_aggregates_per_run(
        self, test_db, test_organization, db_user, db_test_configuration, db_test_run
    ):
        org_id = test_organization.id
        user_id = db_user.id

        for execution, verdict in [
            ("ok", "pass"),
            ("ok", "fail"),
            ("error", None),
            # Apart from errors: the pass rate leaves a cancelled test out.
            ("cancelled", None),
        ]:
            _result(
                test_db, db_test_run, db_test_configuration, org_id, user_id, execution, verdict
            )
        test_db.commit()

        stats = get_test_statistics_for_runs(test_db, [db_test_run.id])

        assert stats[str(db_test_run.id)] == {
            "total": 4,
            "passed": 1,
            "failed": 1,
            "errors": 1,
            "cancelled": 1,
        }

    def test_run_with_no_results_gets_zero_bucket(self, test_db):
        run_id = uuid4()

        stats = get_test_statistics_for_runs(test_db, [run_id])

        assert stats[str(run_id)] == {
            "total": 0,
            "passed": 0,
            "failed": 0,
            "errors": 0,
            "cancelled": 0,
        }


@pytest.mark.unit
class TestSeveralTrials:
    @pytest.fixture
    def play(self, test_db, test_organization, db_user, db_test_configuration, db_test_run):
        def _play(trials, metrics=None):
            """One test with a result per ``(trial_index, execution, verdict)``, oldest first."""
            test = models.Test(user_id=db_user.id, organization_id=test_organization.id)
            test_db.add(test)
            test_db.flush()
            start = datetime(2027, 1, 1, tzinfo=timezone.utc)
            for minute, (trial, execution, verdict) in enumerate(trials):
                result = _result(
                    test_db,
                    db_test_run,
                    db_test_configuration,
                    test_organization.id,
                    db_user.id,
                    execution,
                    verdict,
                )
                result.test_id = test.id
                result.trial_index = trial
                result.test_metrics = {"metrics": metrics} if metrics else None
                result.created_at = start + timedelta(minutes=minute)
            test_db.commit()

        return _play

    def test_a_test_counts_once(self, test_db, db_test_run, play):
        play([(0, "ok", "pass"), (1, "ok", "pass"), (2, "error", None)])
        play([(0, "ok", "pass"), (1, "ok", "fail"), (2, "ok", "pass")])
        play([(0, "error", None), (1, "error", None)])
        play([(0, "ok", "pass")])

        assert get_test_statistics(db_test_run, test_db) == (4, 2, 1, 1, 0)
        assert get_result_statistics(db_test_run, test_db) == (9, 5, 1, 3, 0)
        assert get_test_statistics_for_runs(test_db, [db_test_run.id]) == {
            str(db_test_run.id): {
                "total": 4,
                "passed": 2,
                "failed": 1,
                "errors": 1,
                "cancelled": 0,
            }
        }

    def test_the_newest_result_of_a_trial_counts(self, test_db, db_test_run, play):
        play([(0, "ok", "fail"), (0, "ok", "pass"), (1, "ok", "pass")])

        assert get_test_statistics(db_test_run, test_db) == (1, 1, 0, 0, 0)

    def test_a_later_trial_alone_still_counts(self, test_db, db_test_run, play):
        play([(1, "ok", "fail")])
        play([(1, "ok", "fail"), (1, "ok", "pass")])

        assert get_test_statistics(db_test_run, test_db) == (2, 1, 1, 0, 0)

    def test_the_query_does_not_grow_with_the_tests(self, test_db, db_test_run, play):
        """Postgres refuses a statement with more than 65,535 values."""
        sent = []

        def count(conn, cursor, statement, parameters, context, executemany):
            sent.append(len(parameters or ()))

        event.listen(test_db.get_bind(), "before_cursor_execute", count)
        try:
            sizes = []
            for _ in range(2):
                play([(0, "ok", "pass"), (1, "ok", "fail")])
                sent.clear()
                get_test_statistics_for_runs(test_db, [db_test_run.id])
                sizes.append(max(sent))
        finally:
            event.remove(test_db.get_bind(), "before_cursor_execute", count)

        assert sizes[0] == sizes[1]

    def test_a_rewritten_metric_counts_once_beside_a_trial_without_metrics(
        self, test_db, db_test_run, play
    ):
        play([(0, "ok", "pass"), (0, "ok", "pass"), (1, "error", None)])
        for result in test_db.query(models.TestResult).filter_by(trial_index=0):
            test_db.add(
                models.MetricResult(
                    test_result_id=result.id,
                    organization_id=result.organization_id,
                    source="test",
                    level="metric",
                    metric_name="Refund policy",
                    is_successful=True,
                    occurred_at=result.created_at,
                )
            )
        test_db.commit()

        (left_out,) = extra_metric_results(test_db).all()
        assert left_out.row_id is not None

    def test_a_soft_deleted_trial_is_left_out(self, test_db, db_test_run, play):
        play([(0, "ok", "pass"), (1, "ok", "fail"), (2, "ok", "pass")])
        failed = test_db.query(models.TestResult).filter_by(
            test_run_id=db_test_run.id, verdict="fail"
        )
        failed.one().deleted_at = datetime.now(timezone.utc)
        test_db.commit()

        assert get_test_statistics(db_test_run, test_db) == (1, 1, 0, 0, 0)
        assert list(get_trials(test_db, [db_test_run.id]).values()) == [[Outcome.PASS] * 2]
        assert extra_results(test_db).count() == 1

    def test_two_results_of_one_trial_count_as_before(self, test_db, db_test_run, play):
        play([(0, "ok", "fail"), (0, "ok", "pass")])

        assert get_test_statistics(db_test_run, test_db) == (2, 1, 1, 0, 0)

    def test_the_summary_counts_a_test_without_a_verdict_once(self, test_db, db_test_run, play):
        skipped = {"a": {"is_successful": None, "not_applicable": True, "reason": "No context."}}
        nothing = ("ok", "inconclusive")
        play([(0, "ok", "pass"), (1, *nothing), (2, *nothing)], skipped)
        play([(0, *nothing), (1, *nothing), (2, *nothing)], skipped)
        play([(0, *nothing)])

        summary = TestRunProcessor(lambda *args, **kwargs: None).process_test_run_results(
            test_db, db_test_run, str(db_test_run.id), datetime.now(timezone.utc)
        )

        assert summary["total_tests"] == 3
        assert (summary["tests_not_applicable"], summary["tests_inconclusive"]) == (1, 1)

    def test_an_errored_trial_leaves_the_run_partial(self, test_db, db_test_run, play):
        play([(0, "ok", "pass"), (1, "error", None)])

        summary = TestRunProcessor(lambda *args, **kwargs: None).process_test_run_results(
            test_db, db_test_run, str(db_test_run.id), datetime.now(timezone.utc)
        )

        assert db_test_run.status.name == "Partial"
        assert (summary["total_tests"], summary["tests_passed"]) == (1, 1)
        assert summary["total_results"] == 2


@pytest.mark.unit
def test_get_test_context_returns_endpoint_id_not_url():
    # The summary email links to the endpoint's frontend page, never its target URL.
    endpoint_id = uuid4()
    config = SimpleNamespace(
        test_set=SimpleNamespace(name="Set"),
        endpoint=SimpleNamespace(
            id=endpoint_id,
            name="Endpoint",
            url="http://target.internal:4000/v1/chat",
            project=SimpleNamespace(name="Project"),
        ),
    )

    assert get_test_context(config) == ("Set", "Endpoint", str(endpoint_id), "Project")


@pytest.mark.unit
def test_summary_names_the_errors_apart_from_the_cancelled_tests():
    from datetime import datetime, timezone

    summary = build_summary_data(
        "run-1",
        "failed",
        "Partial",
        10,
        6,
        0,
        4,
        None,
        "Set",
        "Endpoint",
        "ep-1",
        "Project",
        datetime.now(timezone.utc),
        tests_cancelled=1,
    )
    assert (summary["execution_errors"], summary["tests_cancelled"], summary["tests_errored"]) == (
        4,
        1,
        3,
    )


class TestNothingJudged:
    def _summary(self, passed, not_applicable=0):
        return build_summary_data(
            "run", "success", "Complete", 10, passed, 0, 0, None, "set", "endpoint", "e", "project",
            datetime(2027, 1, 1), tests_not_applicable=not_applicable,
        )  # fmt: skip

    def test_the_summary_counts_the_tests_without_a_verdict(self):
        summary = self._summary(5, not_applicable=4)
        assert (summary["tests_not_applicable"], summary["tests_inconclusive"]) == (4, 1)
        assert summary["status_details"] == (
            "5 tests passed, 4 tests not applicable, 1 test inconclusive"
        )

    def test_the_email_does_not_say_every_test_passed(self):
        from rhesis.backend.notifications.email.template_service import (
            EmailTemplate,
            TemplateService,
        )

        def email(passed, not_applicable=0):
            return TemplateService().render_template(
                EmailTemplate.TEST_EXECUTION_SUMMARY,
                {
                    "task_name": "Nightly",
                    "recipient_name": "Sam",
                    **self._summary(passed, not_applicable),
                },
            )

        assert "Every test passed." in email(10)
        undecided = email(5, not_applicable=4)
        assert "Every test passed." not in undecided
        assert "4 not applicable, 1 inconclusive." in undecided
        assert "Not applicable" in undecided and "Inconclusive" in undecided
