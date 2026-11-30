"""Stored metric results in API responses: per span in the trace detail, with badges; on
test results with their trace; and the unit labels of targets."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import status
from rhesis.telemetry.schemas import SpanKind, StatusCode

from rhesis.backend.app.crud.telemetry import update_trace_turn_metrics
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.metric_results import store_trace_rows
from rhesis.backend.app.services.telemetry.span_storage import store_spans
from tests.backend.fixtures.metric_results import write_metric_rows

ROOT, TOOL, OTHER = "1" * 16, "a" * 16, "b" * 16


def _store_trace(db, organization_id, project_id, test_result_id=None):
    trace_id = uuid4().hex
    start = datetime.now(timezone.utc)
    spans = [
        OTELSpanCreate(
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent,
            project_id=project_id,
            environment="production",
            span_name=name,
            span_kind=SpanKind.SERVER,
            start_time=start + timedelta(milliseconds=i),
            end_time=start + timedelta(milliseconds=i + 100),
            status_code=StatusCode.OK,
            attributes={},
        )
        for i, (span_id, parent, name) in enumerate(
            [
                (ROOT, None, "function.chat"),
                (TOOL, ROOT, "function.issue_refund"),
                (OTHER, ROOT, "function.lookup"),
            ]
        )
    ]
    rows = store_spans(db, spans, organization_id)
    if test_result_id:
        for row in rows:
            row.test_result_id = test_result_id
        db.flush()
    return trace_id, rows


def _unit(span_id, passed, **extra):
    return {"span_id": span_id, "name": "issue_refund", "is_successful": passed, **extra}


TURN_METRICS = {
    "execution_time": 12.0,
    "metrics": {
        "Refunds": {
            "is_successful": False,
            "target": "tool_call",
            "spans": [_unit(TOOL, False, measured=4200), _unit(OTHER, True)],
        },
        "Fluency": {"is_successful": None, "not_applicable": True, "reason": "no text"},
    },
}


def _walk(nodes):
    for node in nodes:
        yield node
        yield from _walk(node["children"])


@pytest.mark.integration
class TestTraceDetail:
    def test_results_sit_on_their_spans_with_a_worst_verdict_each(
        self, authenticated_client, test_db, test_organization, db_project
    ):
        trace_id, (root, _, _) = _store_trace(
            test_db, str(test_organization.id), str(db_project.id)
        )
        store_trace_rows(test_db, root, ROOT, TURN_METRICS["metrics"], [])
        store_trace_rows(test_db, root, None, {"Goal": {"is_successful": True}}, [])
        update_trace_turn_metrics(test_db, str(root.id), TURN_METRICS)

        response = authenticated_client.get(
            f"/telemetry/traces/{trace_id}", params={"project_id": str(db_project.id)}
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        nodes = {node["span_id"]: node for node in _walk(body["root_spans"])}
        on_root = {(r["metric_name"], r["level"]) for r in nodes[ROOT]["metric_results"]}
        assert on_root == {("Refunds", "metric"), ("Fluency", "metric"), ("Goal", "metric")}
        [tool] = nodes[TOOL]["metric_results"]
        assert (tool["level"], tool["verdict"], tool["measured"]) == ("unit", "fail", 4200)
        assert body["span_verdicts"] == {ROOT: "fail", TOOL: "fail", OTHER: "pass"}
        # The typed trace_metrics gives back what was stored, without added keys.
        assert nodes[ROOT]["trace_metrics"] == {"turn_metrics": TURN_METRICS}
        assert nodes[TOOL]["trace_metrics"] is None

    def test_a_trace_without_results_has_no_badges(
        self, authenticated_client, test_db, test_organization, db_project
    ):
        trace_id, _ = _store_trace(test_db, str(test_organization.id), str(db_project.id))

        body = authenticated_client.get(
            f"/telemetry/traces/{trace_id}", params={"project_id": str(db_project.id)}
        ).json()

        assert body["span_verdicts"] == {}
        assert all(node["metric_results"] == [] for node in _walk(body["root_spans"]))


@pytest.mark.integration
class TestTestResultResponses:
    def test_a_result_carries_its_rows_and_its_trace(
        self,
        authenticated_client,
        test_db,
        test_organization,
        db_project,
        db_user,
        db_status,
        db_endpoint,
    ):
        from tests.backend.crud.test_metric_result_crud import make_test_result

        result = make_test_result(
            test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
        )
        result.test_metrics = {"metrics": TURN_METRICS["metrics"]}
        trace_id, _ = _store_trace(
            test_db, str(test_organization.id), str(db_project.id), result.id
        )
        write_metric_rows(test_db, result)
        test_db.commit()

        body = authenticated_client.get(f"/test_results/{result.id}").json()
        listed = authenticated_client.get(
            "/test_results/", params={"$filter": f"id eq {result.id}"}
        ).json()

        assert body["trace_id"] == trace_id
        levels = sorted((r["metric_name"], r["level"]) for r in body["metric_results"])
        assert levels == [
            ("Fluency", "metric"),
            ("Refunds", "metric"),
            ("Refunds", "unit"),
            ("Refunds", "unit"),
        ]
        assert [r["verdict"] for r in body["metric_results"] if r["metric_name"] == "Fluency"] == [
            "not_applicable"
        ]
        assert [item["trace_id"] for item in listed] == [trace_id]
        assert len(listed[0]["metric_results"]) == 4
