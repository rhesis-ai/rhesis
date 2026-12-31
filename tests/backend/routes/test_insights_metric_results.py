"""Insights over metric_result: the metric entity by source and target, not applicable kept
out of count, and metric_unit by span name and agent."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.scope import RequestScope
from rhesis.backend.app.services.metric_results import Subject, store_metric_results
from rhesis.backend.metrics.result_builder import MetricResultBuilder
from tests.backend.metrics.test_judge_reports_its_own_error import OUTAGE, evaluate, numeric

WHEN = datetime(2026, 10, 1, 12, tzinfo=timezone.utc)


def _unit(name, agent, passed, *, kind="tool.invoke", **extra):
    return {
        "span_id": uuid4().hex[:16],
        "name": name,
        "kind": kind,
        "agent": agent,
        "score": 1.0 if passed else 0.0,
        "is_successful": passed,
        **extra,
    }


TOOL_METRIC = {
    "is_successful": False,
    "target": "tool_call",
    "spans": [
        _unit("issue_refund", "billing", False),
        _unit("issue_refund", "billing", False),
        _unit("issue_refund", "billing", True),
        _unit("lookup", "support", True),
        {**_unit("lookup", "support", None), "not_applicable": True},
    ],
}


@pytest.fixture
def results(test_db, test_organization, db_user, db_project, db_status, db_endpoint):
    """One test result and one production turn, in the client's project."""
    org = test_organization.id
    config = models.TestConfiguration(
        organization_id=org, user_id=db_user.id, endpoint_id=db_endpoint.id
    )
    test_db.add(config)
    test_db.flush()
    run = models.TestRun(
        name="Run", organization_id=org, user_id=db_user.id, test_configuration_id=config.id
    )
    test = models.Test(organization_id=org, user_id=db_user.id, status_id=db_status.id)
    test_db.add_all([run, test])
    test_db.flush()
    result = models.TestResult(
        test_id=test.id,
        test_run_id=run.id,
        test_configuration_id=config.id,
        organization_id=org,
        project_id=db_project.id,
        user_id=db_user.id,
    )
    test_db.add(result)
    test_db.flush()

    def subject(key, **values):
        return Subject(
            key=key, organization_id=org, project_id=db_project.id, occurred_at=WHEN, **values
        )

    store_metric_results(
        test_db,
        subject(SubjectKey.for_test_result(result.id), test_run_id=run.id),
        {
            "Refunds": TOOL_METRIC,
            "Retrieval": {"is_successful": None, "not_applicable": True, "target": "retrieval"},
            "Fluency": {"is_successful": True, "score": 0.8, "target": "turn"},
        },
        {},
    )
    trace_id = uuid4().hex
    store_metric_results(
        test_db,
        subject(
            SubjectKey.for_trace(db_project.id, trace_id, "1" * 16),
            trace_id=trace_id,
            environment="production",
        ),
        {
            "Refunds": {
                **TOOL_METRIC,
                "spans": [_unit("issue_refund", "billing", False)],
            },
            "Fluency": {"is_successful": False, "score": 0.2, "target": "turn"},
        },
        {},
    )
    test_db.commit()
    previous = test_db.info.get("_scope")
    test_db.info["_scope"] = RequestScope(
        organization_id=str(org), user_id=str(db_user.id), project_id=str(db_project.id)
    )
    yield {"test_id": str(test.id), "run_id": str(run.id)}
    if previous is None:
        test_db.info.pop("_scope", None)
    else:
        test_db.info["_scope"] = previous


@pytest.fixture
def judge_outage(results, test_db, test_organization, db_user, db_project, db_status):
    """Ten more results in the run: "Helpful" scored eight of them 5.0 and errored on two."""
    judge = {"backend": "rhesis", "name": "Helpful", "class_name": "NumericJudge"}
    judged = MetricResultBuilder.success(score=5.0, reason="good", is_successful=True, **judge)
    errored = MetricResultBuilder.error(reason="Error: rate limited", error="rate limited", **judge)
    org = test_organization.id
    for entry in [judged] * 8 + [errored] * 2:
        test = models.Test(organization_id=org, user_id=db_user.id, status_id=db_status.id)
        test_db.add(test)
        test_db.flush()
        result = models.TestResult(
            test_id=test.id,
            test_run_id=results["run_id"],
            organization_id=org,
            project_id=db_project.id,
            user_id=db_user.id,
        )
        test_db.add(result)
        test_db.flush()
        subject = Subject(
            key=SubjectKey.for_test_result(result.id),
            organization_id=org,
            project_id=db_project.id,
            occurred_at=WHEN,
        )
        store_metric_results(test_db, subject, {"Helpful": entry}, {})
    test_db.commit()


@pytest.fixture
def mixed_metrics(results, test_db, test_organization, db_project):
    """Metrics that ended each way on production turns, stored as the evaluators store them."""
    judge = {"backend": "rhesis", "class_name": "NumericJudge"}

    def judged(name, passed):
        return MetricResultBuilder.success(
            score=1.0 if passed else 0.0, reason="", is_successful=passed, name=name, **judge
        )

    def errored(name):
        return MetricResultBuilder.error(
            reason="Error: timed out", error="timed out", name=name, **judge
        )

    def not_applicable(name):
        return {"is_successful": None, "not_applicable": True, "target": "turn"}

    outcomes = {
        "All errored": [errored("All errored")] * 2,
        "All failed": [judged("All failed", False)] * 2,
        "Pass and error": [judged("Pass and error", True), errored("Pass and error")],
        "One of four": [judged("One of four", i == 0) for i in range(4)],
        "Nothing to judge": [not_applicable("Nothing to judge")] * 2,
    }
    for name, entries in outcomes.items():
        for entry in entries:
            trace_id = uuid4().hex
            store_metric_results(
                test_db,
                Subject(
                    key=SubjectKey.for_trace(db_project.id, trace_id, "1" * 16),
                    organization_id=test_organization.id,
                    project_id=db_project.id,
                    occurred_at=WHEN,
                    trace_id=trace_id,
                    environment="production",
                ),
                {name: entry},
                {},
            )
    test_db.commit()
    return list(outcomes)


def _rows(client, entity, group_by, measures, **params):
    response = client.get(
        "/insights/",
        params={"entity": entity, "group_by": group_by, "measures": measures, **params},
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()["rows"]


def _key(row, *names):
    return tuple(row[name] for name in names)


@pytest.mark.unit
class TestMetricEntity:
    def test_not_applicable_is_counted_apart(self, authenticated_client, results):
        rows = _rows(
            authenticated_client,
            "metric",
            ["metric"],
            ["count", "not_applicable", "passed", "failed"],
            sources=["test"],
        )

        by = {row["metric"]: _key(row, "count", "not_applicable", "passed") for row in rows}
        assert by == {"Fluency": (1, 0, 1), "Refunds": (1, 0, 0), "Retrieval": (0, 1, 0)}

    def test_production_and_tests_side_by_side(self, authenticated_client, results):
        rows = _rows(
            authenticated_client,
            "metric",
            ["source", "target"],
            ["count", "pass_rate"],
            metric_names=["Fluency"],
        )

        assert {_key(r, "source", "target"): r["pass_rate"] for r in rows} == {
            ("test", "turn"): 100.0,
            ("trace", "turn"): 0.0,
        }

    def test_a_judge_outage_moves_neither_the_pass_rate_nor_the_scores(
        self, authenticated_client, judge_outage
    ):
        """8 of the 8 judged passed, all scored 5.0. Counted as 0.0 fails, the two errors
        would give 8 / 10 = 80% and 40 / 10 = 4.0."""
        [row] = _rows(
            authenticated_client,
            "metric",
            ["metric"],
            [
                "count",
                "passed",
                "failed",
                "error_count",
                "automated_failed",
                "pass_rate",
                "avg_score",
                "min_score",
            ],
            metric_names=["Helpful"],
        )

        assert _key(row, "count", "passed", "failed", "automated_failed") == (10, 8, 0, 0)
        assert row["error_count"] == 2
        assert _key(row, "pass_rate", "avg_score", "min_score") == (100.0, 5.0, 5.0)

    def test_errors_are_counted_apart_from_results_without_a_verdict(
        self, authenticated_client, results, test_db, test_organization, db_project
    ):
        """An error a reviewer then judged counts under their verdict."""
        entries = {
            "Errored": {"is_successful": False, "score": 0.0, "error": "timed out"},
            "Reviewed": {
                "is_successful": True,
                "score": 0.0,
                "override": {"original_value": False, "original_error": "timed out"},
            },
            "No verdict": {"is_successful": None, "score": 0.5},
            "Not applicable": {"is_successful": None, "not_applicable": True},
            "Both": {"is_successful": None, "not_applicable": True, "error": "timed out"},
        }
        trace_id = uuid4().hex
        subject = Subject(
            key=SubjectKey.for_trace(db_project.id, trace_id, "1" * 16),
            organization_id=test_organization.id,
            project_id=db_project.id,
            occurred_at=WHEN,
            trace_id=trace_id,
        )
        store_metric_results(test_db, subject, entries, {})
        test_db.commit()

        rows = _rows(
            authenticated_client,
            "metric",
            ["metric"],
            ["count", "passed", "failed", "error_count"],
            metric_names=list(entries),
        )

        assert {r["metric"]: _key(r, "count", "passed", "failed", "error_count") for r in rows} == {
            "Errored": (1, 0, 0, 1),
            "Reviewed": (1, 1, 0, 0),
            "No verdict": (1, 0, 0, 0),
            "Not applicable": (0, 0, 0, 0),
            "Both": (0, 0, 0, 0),
        }

    def test_a_real_judge_whose_model_is_down_is_counted_as_errored(
        self, authenticated_client, results, test_db, test_organization, db_project
    ):
        """From the judge to the API: two outages, one pass and one fail."""
        good, bad = {"score": 0.9, "reason": "good"}, {"score": 0.1, "reason": "bad"}
        for reply in (RuntimeError(OUTAGE), RuntimeError(OUTAGE), good, bad):
            trace_id = uuid4().hex
            subject = Subject(
                key=SubjectKey.for_trace(db_project.id, trace_id, "1" * 16),
                organization_id=test_organization.id,
                project_id=db_project.id,
                occurred_at=WHEN,
                trace_id=trace_id,
            )
            entry = evaluate(*numeric(reply), is_async=False)
            store_metric_results(test_db, subject, {"Helpful": entry}, {})
        test_db.commit()

        [row] = _rows(
            authenticated_client,
            "metric",
            ["metric"],
            ["count", "passed", "failed", "error_count", "pass_rate", "avg_score"],
            metric_names=["Helpful"],
        )

        assert _key(row, "count", "passed", "failed", "error_count") == (4, 1, 1, 2)
        assert _key(row, "pass_rate", "avg_score") == (50.0, 0.5)

    def test_nothing_judged_has_no_pass_rate(self, authenticated_client, mixed_metrics):
        """0.0 is kept for a metric that was judged and always failed."""
        rows = _rows(
            authenticated_client,
            "metric",
            ["metric"],
            ["count", "passed", "failed", "pass_rate"],
            metric_names=mixed_metrics,
        )

        by = {r["metric"]: _key(r, "count", "passed", "failed", "pass_rate") for r in rows}
        assert by == {
            "All errored": (2, 0, 0, None),
            "All failed": (2, 0, 2, 0.0),
            "Pass and error": (2, 1, 0, 100.0),
            "One of four": (4, 1, 3, 25.0),
            "Nothing to judge": (0, 0, 0, None),
        }

    @pytest.mark.parametrize(
        "order_by, judged",
        [
            ("pass_rate", ["All failed", "One of four", "Pass and error"]),
            ("-pass_rate", ["Pass and error", "One of four", "All failed"]),
        ],
    )
    def test_nothing_judged_sorts_last_both_ways(
        self, authenticated_client, mixed_metrics, order_by, judged
    ):
        rows = _rows(
            authenticated_client,
            "metric",
            ["metric"],
            ["pass_rate"],
            metric_names=mixed_metrics,
            order_by=[order_by, "metric"],
        )

        assert [r["metric"] for r in rows] == [*judged, "All errored", "Nothing to judge"]

    def test_no_rows_at_all_has_no_pass_rate(self, authenticated_client, results):
        [row] = _rows(
            authenticated_client, "metric", [], ["count", "pass_rate"], metric_names=["Never run"]
        )

        assert row == {"count": 0, "pass_rate": None}

    def test_ids_come_from_test_rows_only(self, authenticated_client, results):
        response = authenticated_client.get(
            "/insights/ids", params={"entity": "metric", "outcome": "fail"}
        )

        assert response.json()["ids"] == [results["test_id"]]


@pytest.mark.unit
class TestMetricUnitEntity:
    def test_a_tool_call_metric_by_tool_name(self, authenticated_client, results):
        rows = _rows(
            authenticated_client,
            "metric_unit",
            ["span_name"],
            ["count", "passed", "failed", "not_applicable", "pass_rate"],
            metric_names=["Refunds"],
        )

        by = {
            row["span_name"]: _key(row, "count", "failed", "not_applicable", "pass_rate")
            for row in rows
        }
        assert by == {"issue_refund": (4, 3, 0, 25.0), "lookup": (1, 0, 1, 100.0)}

    def test_a_group_with_nothing_judged_has_no_pass_rate(
        self, authenticated_client, results, test_db, test_organization, db_project
    ):
        trace_id = uuid4().hex
        spans = [{**_unit("search", "billing", None), "not_applicable": True}]
        store_metric_results(
            test_db,
            Subject(
                key=SubjectKey.for_trace(db_project.id, trace_id, "2" * 16),
                organization_id=test_organization.id,
                project_id=db_project.id,
                occurred_at=WHEN,
                trace_id=trace_id,
            ),
            {"Refunds": {**TOOL_METRIC, "spans": spans}},
            {},
        )
        test_db.commit()

        rows = _rows(
            authenticated_client,
            "metric_unit",
            ["span_name"],
            ["pass_rate"],
            metric_names=["Refunds"],
            order_by=["pass_rate"],
        )

        # issue_refund: 1 of 4 passed; lookup: 1 of 1, its other call not applicable.
        assert [_key(r, "span_name", "pass_rate") for r in rows] == [
            ("issue_refund", 25.0),
            ("lookup", 100.0),
            ("search", None),
        ]

    def test_by_agent_in_production_only(self, authenticated_client, results):
        rows = _rows(
            authenticated_client,
            "metric_unit",
            ["agent", "span_kind"],
            ["count", "failed"],
            sources=["trace"],
        )

        assert [_key(r, "agent", "span_kind", "count", "failed") for r in rows] == [
            ("billing", "tool.invoke", 1, 1)
        ]

    def test_by_test_run_with_its_endpoint(self, authenticated_client, results):
        rows = _rows(
            authenticated_client,
            "metric_unit",
            ["test_run", "endpoint"],
            ["count"],
            sources=["test"],
        )

        (row,) = rows
        assert (row["test_run_id"], row["count"]) == (results["run_id"], 4)
        assert row["endpoint_id"] is not None

    def test_failing_test_ids(self, authenticated_client, results):
        response = authenticated_client.get(
            "/insights/ids",
            params={"entity": "metric_unit", "outcome": "fail", "span_names": ["issue_refund"]},
        )

        assert response.json()["ids"] == [results["test_id"]]

    def test_a_test_only_dimension_is_refused(self, authenticated_client, results):
        response = authenticated_client.get(
            "/insights/",
            params={"entity": "metric_unit", "measures": "count", "group_by": "requirement"},
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST


def test_leaving_development_runs_out_can_keep_production(authenticated_client, results, test_db):
    """Production results belong to no run, so a run scope alone would drop them too."""

    def judged(**runs):
        query = {"entity": "metric_unit", "measures": ["count"], "group_by": ["source"]}
        response = authenticated_client.post("/insights/query", json={"q": {**query, "runs": runs}})
        assert response.status_code == status.HTTP_200_OK, response.text
        return {row["source"] for row in response.json()["q"]["rows"]}

    assert judged(include_dev_runs=False, include_production=True) == {"test", "trace"}
    test_db.get(models.TestRun, results["run_id"]).origin = "local"
    test_db.commit()
    assert judged(include_dev_runs=False, include_production=True) == {"trace"}
    assert judged(include_dev_runs=False) == set()
    assert judged() == {"test"}
