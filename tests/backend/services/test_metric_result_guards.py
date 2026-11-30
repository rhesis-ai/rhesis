"""Row writes that can't fail on one odd value, report the failures they can't avoid, and
trust a posted metric id only when it checks out."""

import logging
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import text

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricResultLevel
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.services import metric_results
from rhesis.backend.app.services.metric_results import (
    WRITE_FAILED_MARKER,
    Subject,
    build_rows,
    store_metric_results,
    store_trace_rows,
    sync_posted_test_result_rows,
)
from tests.backend.crud.test_metric_result_crud import make_test_result

NOW = datetime.now(timezone.utc)


def _subject(**values):
    return Subject(
        key=values.pop("key", SubjectKey.for_test_result(uuid4())),
        organization_id=uuid4(),
        project_id=uuid4(),
        occurred_at=NOW,
        **values,
    )


def _units(*units):
    return {"m": {"is_successful": False, "target": "turn", "spans": list(units)}}


@pytest.mark.unit
class TestNormalising:
    def test_a_turn_out_of_range_or_repeated_keeps_its_unit(self, caplog):
        units = _units(
            {"span_id": "a" * 16, "turn": 0, "is_successful": True},
            {"span_id": "b" * 16, "turn": 0, "is_successful": False},
            {"span_id": "c" * 16, "turn": 10**9, "is_successful": True},
        )

        with caplog.at_level(logging.WARNING):
            rows = build_rows(_subject(), units, {}, {})

        indexes = [row["unit_index"] for row in rows if row["level"] == "unit"]
        assert indexes == [0, 1, 2]
        assert "twice" in caplog.text and "out of range" in caplog.text

    def test_odd_values_are_normalised_not_fatal(self):
        unit = {
            "span_id": "a" * 16,
            "trace_id": "x" * 40,
            "is_successful": "yes",
            "reason": "bad\x00byte",
            "measured": float("nan"),
            "agent": "",
            "score": float("inf"),
        }

        _, row = build_rows(_subject(), _units(unit), {}, {})

        assert row["trace_id"] is None
        assert row["is_successful"] is None
        assert row["reason"] == "badbyte"
        assert row["measured"] is None
        assert row["agent_name"] is None
        assert row["score"] is None

    def test_a_stored_trace_wins_over_a_units_own(self):
        _, row = build_rows(
            _subject(trace_id="s" * 32), _units({"span_id": "a" * 16, "trace_id": "u" * 32}), {}, {}
        )

        assert row["trace_id"] == "s" * 32


@pytest.fixture
def result(test_db, test_organization, db_project, db_user, db_status, db_endpoint):
    return make_test_result(
        test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
    )


def _result_subject(result):
    return Subject(
        key=SubjectKey.for_test_result(result.id),
        organization_id=result.organization_id,
        project_id=result.project_id,
        occurred_at=NOW,
        test_run_id=result.test_run_id,
    )


def _rows(test_db, **criteria):
    test_db.expire_all()
    return test_db.query(models.MetricResult).filter_by(**criteria).all()


@pytest.mark.integration
class TestStoring:
    def test_missing_measurements_are_sql_null(self, test_db, result):
        store_metric_results(test_db, _result_subject(result), {"m": {"is_successful": True}}, {})

        nulls = test_db.execute(
            text(
                "SELECT measured IS NULL AND expected IS NULL FROM metric_result"
                " WHERE test_result_id = :r"
            ),
            {"r": result.id},
        ).scalar()
        assert nulls is True

    def test_a_job_path_failure_is_logged_counted_and_kept_apart(self, test_db, result, caplog):
        before = metric_results.write_failures
        with (
            patch.object(metric_results, "replace_results", side_effect=RuntimeError("boom")),
            caplog.at_level(logging.ERROR),
        ):
            written = store_metric_results(
                test_db, _result_subject(result), {"m": {"is_successful": True}}, {}
            )

        assert written == 0
        assert metric_results.write_failures == before + 1
        assert WRITE_FAILED_MARKER in caplog.text
        assert str(result.id) in caplog.text and "['m']" in caplog.text
        # The session is still usable: the savepoint took the failure.
        assert test_db.query(models.TestResult).filter_by(id=result.id).one()

    def test_the_api_path_raises(self, test_db, result):
        result.test_metrics = {"metrics": {"m": {"is_successful": True}}}
        with (
            patch.object(metric_results, "replace_results", side_effect=RuntimeError("boom")),
            pytest.raises(RuntimeError),
        ):
            sync_posted_test_result_rows(test_db, result)


def _metric(db, org, user, name):
    metric = models.Metric(
        name=name, evaluation_prompt="p", score_type="numeric", organization_id=org, user_id=user
    )
    db.add(metric)
    db.flush()
    return metric


@pytest.mark.integration
class TestPostedMetricIds:
    def _post(self, test_db, result, entry):
        result.test_metrics = {"metrics": {entry["name"]: entry["value"]}}
        test_db.flush()
        sync_posted_test_result_rows(test_db, result)
        [row] = [
            r
            for r in _rows(test_db, test_result_id=result.id)
            if r.level == MetricResultLevel.METRIC.value
        ]
        return row.metric_id

    def test_a_posted_id_of_that_name_is_kept(self, test_db, result, db_user):
        name = f"Twin {uuid4().hex[:6]}"
        chosen = _metric(test_db, result.organization_id, db_user.id, name)
        _metric(test_db, result.organization_id, db_user.id, name)

        stored = self._post(
            test_db,
            result,
            {"name": name, "value": {"is_successful": True, "metric_id": str(chosen.id)}},
        )

        assert stored == chosen.id

    def test_a_posted_id_of_another_metric_falls_back_to_the_name(self, test_db, result, db_user):
        named = _metric(test_db, result.organization_id, db_user.id, f"Real {uuid4().hex[:6]}")
        other = _metric(test_db, result.organization_id, db_user.id, f"Other {uuid4().hex[:6]}")

        stored = self._post(
            test_db,
            result,
            {"name": named.name, "value": {"is_successful": True, "metric_id": str(other.id)}},
        )

        assert stored == named.id

    def test_an_unknown_or_malformed_id_is_dropped(self, test_db, result):
        for posted in (str(uuid4()), "not-a-uuid"):
            stored = self._post(
                test_db,
                result,
                {
                    "name": f"N {uuid4().hex[:6]}",
                    "value": {"is_successful": True, "metric_id": posted},
                },
            )
            assert stored is None


@pytest.mark.integration
def test_a_production_reevaluation_replaces_the_subjects_rows(
    test_db, test_organization, db_project
):
    from tests.backend.services.test_metric_results import _store_trace

    trace_id, (root, _) = _store_trace(test_db, str(test_organization.id), str(db_project.id))

    store_trace_rows(test_db, root, root.span_id, {"a": {"is_successful": True}}, [])
    store_trace_rows(test_db, root, root.span_id, {"b": {"is_successful": False}}, [])

    assert [r.metric_name for r in _rows(test_db, trace_id=trace_id)] == ["b"]
