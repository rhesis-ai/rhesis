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
