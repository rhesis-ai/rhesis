"""Metrics a test's trace couldn't be judged by are listed on the run, once each."""

import pytest
from sqlalchemy.orm.attributes import flag_modified

from rhesis.backend.app.crud.test_run import add_left_out_metrics

NOT_JUDGED = {"id": "m-1", "name": "Each turn polite", "reason": "Not judged: no turn stamps."}


def _attributes(db, run):
    db.expire(run)
    return run.attributes


@pytest.mark.integration
class TestAddLeftOutMetrics:
    def test_the_plan_and_the_configuration_tab_list_it(self, test_db, db_test_run):
        db_test_run.attributes = {**db_test_run.attributes, "metric_plan": {"left_out": []}}
        flag_modified(db_test_run, "attributes")
        test_db.flush()

        add_left_out_metrics(test_db, str(db_test_run.id), [NOT_JUDGED])

        attributes = _attributes(test_db, db_test_run)
        assert attributes["left_out_metrics"] == [NOT_JUDGED]
        assert attributes["metric_plan"]["left_out"] == [NOT_JUDGED]
        assert attributes["environment"] == "test"

    def test_each_metric_is_listed_once(self, test_db, db_test_run):
        other = {"id": "m-2", "name": "Retrieval", "reason": "Not judged: no turn stamps."}

        add_left_out_metrics(test_db, str(db_test_run.id), [NOT_JUDGED])
        add_left_out_metrics(test_db, str(db_test_run.id), [NOT_JUDGED, other])

        assert _attributes(test_db, db_test_run)["left_out_metrics"] == [NOT_JUDGED, other]

    def test_a_run_without_a_plan_gets_none(self, test_db, db_test_run):
        add_left_out_metrics(test_db, str(db_test_run.id), [NOT_JUDGED])

        assert "metric_plan" not in _attributes(test_db, db_test_run)


@pytest.mark.integration
class TestPlannedMetricsByTest:
    @pytest.mark.parametrize(
        "plan",
        [
            None,
            {"test_order": ["t-1", "t-2"], "applies": {"t-1": ["m-1"]}},
            # A plan made before ``applies``.
            {"test_order": ["t-1", "t-2"], "cell_keys": {"t-2": ["m-1"]}},
        ],
    )
    def test_matches_asking_test_by_test(self, test_db, db_test_run, plan):
        from rhesis.backend.app.crud.test_run import (
            planned_metrics_by_test,
            test_has_planned_metrics,
        )

        if plan is not None:
            db_test_run.attributes = {**db_test_run.attributes, "metric_plan": plan}
            flag_modified(db_test_run, "attributes")
            test_db.flush()
        tests = ["t-1", "t-2", "t-3"]

        found = planned_metrics_by_test(test_db, db_test_run.id, tests)

        assert found == {t: test_has_planned_metrics(test_db, db_test_run.id, t) for t in tests}


class TestLeftOutRecordedOncePerRun:
    def test_a_metric_the_run_recorded_is_not_added_again(self):
        from unittest.mock import patch

        from rhesis.backend.jobs.execution.executors import results

        known = set()
        with patch.object(results, "add_left_out_metrics") as add:
            results._record_left_out(None, "run-1", [NOT_JUDGED], known)
            results._record_left_out(None, "run-1", [NOT_JUDGED], known)

        add.assert_called_once()
        assert known == {"m-1"}
