"""Stored metric results in API responses: per span in the trace detail, with badges; on
test results with their trace; and the unit labels of targets."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import status
from rhesis.telemetry.schemas import SpanKind, StatusCode

from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.metric_results import store_trace_rows
from rhesis.backend.app.services.telemetry.span_storage import store_spans
from tests.backend.fixtures.metric_results import store_test_metrics
from tests.backend.fixtures.outputs import conversation, reply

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

        response = authenticated_client.get(
            f"/telemetry/traces/{trace_id}", params={"project_id": str(db_project.id)}
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        nodes = {node["span_id"]: node for node in _walk(body["root_spans"])}
        # Only what judged the turn sits on its root: the per-span metric's combined row and
        # the conversation's are about the whole trace, and don't colour turn 1 (#3022).
        on_root = {(r["metric_name"], r["level"]) for r in nodes[ROOT]["metric_results"]}
        assert on_root == {("Fluency", "metric")}
        whole = {(r["metric_name"], r["level"]) for r in body["trace_results"]}
        assert whole == {("Refunds", "metric"), ("Goal", "metric")}
        [tool] = nodes[TOOL]["metric_results"]
        assert (tool["level"], tool["verdict"], tool["measured"]) == ("unit", "fail", 4200)
        assert body["span_verdicts"] == {ROOT: "not_applicable", TOOL: "fail", OTHER: "pass"}
        # trace_metrics is rebuilt from the rows: the turn's on its root, the conversation's
        # on the first root.
        trace_metrics = nodes[ROOT]["trace_metrics"]
        turn = trace_metrics["turn_metrics"]["metrics"]
        assert {name: entry["is_successful"] for name, entry in turn.items()} == {
            "Refunds": False,
            "Fluency": None,
        }
        assert trace_metrics["conversation_metrics"]["metrics"]["Goal"]["is_successful"] is True
        assert nodes[TOOL]["trace_metrics"] is None

    def test_a_trace_without_results_has_no_badges(
        self, authenticated_client, test_db, test_organization, db_project
    ):
        trace_id, _ = _store_trace(test_db, str(test_organization.id), str(db_project.id))

        body = authenticated_client.get(
            f"/telemetry/traces/{trace_id}", params={"project_id": str(db_project.id)}
        ).json()

        assert body["span_verdicts"] == {}
        assert body["span_citations"] == {}
        assert all(node["metric_results"] == [] for node in _walk(body["root_spans"]))

    def test_cited_spans_list_the_metrics_citing_them(
        self, authenticated_client, test_db, test_organization, db_project
    ):
        trace_id, (root, _, _) = _store_trace(
            test_db, str(test_organization.id), str(db_project.id)
        )
        cited = [
            {"index": 2, "span_id": TOOL, "kind": "tool.invoke", "name": "issue_refund"},
            {"index": 4, "span_id": None, "kind": "tool.invoke", "name": "reported"},
        ]
        per_unit = {
            "is_successful": False,
            "target": "tool_call",
            "spans": [
                _unit(TOOL, False, relevant_spans=cited[:1]),
                _unit(OTHER, True, relevant_spans=cited[:1]),
            ],
        }
        store_trace_rows(test_db, root, ROOT, {"Refund policy": per_unit}, [])
        store_trace_rows(
            test_db,
            root,
            None,
            {"Trajectory Judge": {"is_successful": True, "relevant_spans": cited}},
            [],
        )

        body = authenticated_client.get(
            f"/telemetry/traces/{trace_id}", params={"project_id": str(db_project.id)}
        ).json()

        citations = body["span_citations"]
        assert set(citations) == {TOOL}
        assert sorted((c["metric_name"], c["source"], c["verdict"]) for c in citations[TOOL]) == [
            ("Refund policy", "trace", "fail"),
            ("Trajectory Judge", "trace", "pass"),
        ]
        [judge] = [r for r in body["trace_results"] if r["metric_name"] == "Trajectory Judge"]
        assert [s["index"] for s in judge["relevant_spans"]] == [2, 4]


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
        trace_id, _ = _store_trace(
            test_db, str(test_organization.id), str(db_project.id), result.id
        )
        store_test_metrics(test_db, result, {"metrics": TURN_METRICS["metrics"]})
        test_db.commit()

        body = authenticated_client.get(f"/test_results/{result.id}").json()
        listed = authenticated_client.get(
            "/test_results/", params={"$filter": f"id eq {result.id}"}
        ).json()
        with_rows = authenticated_client.get(
            "/test_results/",
            params={"$filter": f"id eq {result.id}", "include_metric_results": "true"},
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
        # The drawer and get_trace take the project from the result itself.
        assert body["project_id"] == str(db_project.id)
        assert listed[0]["project_id"] == str(db_project.id)
        # A page leaves the rows out unless asked; the trace id comes either way.
        assert [item["trace_id"] for item in listed] == [trace_id]
        assert listed[0]["metric_results"] == []
        assert len(with_rows[0]["metric_results"]) == 4
        # test_metrics keeps its shape, rebuilt from the rows on every read.
        assert sorted(body["test_metrics"]["metrics"]) == ["Fluency", "Refunds"]
        assert listed[0]["test_metrics"] == body["test_metrics"]
        assert len(body["test_metrics"]["metrics"]["Refunds"]["spans"]) == 2


def _stored(test_db, result_id):
    from rhesis.backend.app import models

    test_db.expire_all()
    return test_db.query(models.MetricResult).filter_by(test_result_id=result_id).all()


@pytest.fixture
def run_parts(test_db, test_organization, db_project, db_user, db_status, db_endpoint):
    from tests.backend.crud.test_metric_result_crud import make_test_result

    template = make_test_result(
        test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
    )
    test_db.commit()
    return template


def _post(client, parts, test_metrics=None):
    body = {
        "test_run_id": str(parts.test_run_id),
        "test_id": str(parts.test_id),
    }
    if test_metrics is not None:
        body["test_metrics"] = test_metrics
    response = client.post("/test_results/", json=body)
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()["id"]


@pytest.mark.integration
class TestPostedResults:
    def test_a_posted_result_counts_in_insights_and_the_grid(
        self, authenticated_client, test_db, run_parts
    ):
        metrics = {"metrics": {"Posted": {"is_successful": False, "score": 0.2}}}
        result_id = _post(authenticated_client, run_parts, metrics)

        rows = authenticated_client.get(
            "/insights/",
            params={
                "entity": "metric",
                "group_by": "metric",
                "measures": ["count", "failed"],
                "test_run_ids": str(run_parts.test_run_id),
            },
        ).json()["rows"]
        grid = authenticated_client.get(f"/test_runs/{run_parts.test_run_id}/verdict-matrix")

        assert [(r["metric"], r["count"], r["failed"]) for r in rows] == [("Posted", 1, 1)]
        assert grid.status_code == status.HTTP_200_OK, grid.text
        # The run has no plan, so its metric rows come from the stored results alone.
        assert [row["metric_name"] for row in grid.json()["rows"]] == ["Posted"]
        assert len(_stored(test_db, result_id)) == 1

    def test_bad_citations_are_dropped_and_reads_still_work(
        self, authenticated_client, test_db, run_parts
    ):
        good = {"index": 2, "span_id": "a" * 16, "kind": "tool.invoke", "name": "lookup"}
        bad = [3, "[4]", {"index": "5"}, {"index": True}, {"index": 6, "name": {"x": 1}}, None]
        metrics = {"metrics": {"Judge": {"is_successful": True, "relevant_spans": [*bad, good]}}}
        result_id = _post(authenticated_client, run_parts, metrics)

        [row] = _stored(test_db, result_id)
        response = authenticated_client.get(
            f"/test_results/{result_id}", params={"include_metric_results": True}
        )

        assert row.relevant_spans == [good]
        assert response.status_code == status.HTTP_200_OK, response.text

    def test_reads_tolerate_bad_citations_already_stored(
        self, authenticated_client, test_db, run_parts
    ):
        from rhesis.backend.app.schemas.metric_result import MetricResultRead

        result_id = _post(
            authenticated_client, run_parts, {"metrics": {"J": {"is_successful": True}}}
        )
        [row] = _stored(test_db, result_id)
        row.relevant_spans = [{"index": "x"}, {"index": 1, "kind": "tool.invoke"}, 7]

        read = MetricResultRead.model_validate(row)

        assert [span.index for span in read.relevant_spans] == [1]

    def test_an_update_replaces_its_rows(self, authenticated_client, test_db, run_parts):
        result_id = _post(
            authenticated_client,
            run_parts,
            {"metrics": {"Old": {"is_successful": True}, "Kept": {"is_successful": True}}},
        )

        response = authenticated_client.put(
            f"/test_results/{result_id}",
            json={"test_metrics": {"metrics": {"Kept": {"is_successful": False}}}},
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [(r.metric_name, r.is_successful) for r in _stored(test_db, result_id)] == [
            ("Kept", False)
        ]
        assert list(response.json()["test_metrics"]["metrics"]) == ["Kept"]

    def test_an_update_without_metrics_leaves_the_rows(
        self, authenticated_client, test_db, run_parts
    ):
        result_id = _post(
            authenticated_client, run_parts, {"metrics": {"M": {"is_successful": True}}}
        )

        authenticated_client.put(
            f"/test_results/{result_id}", json={"test_output": reply("1").dumped()}
        )

        assert [r.metric_name for r in _stored(test_db, result_id)] == ["M"]

    def test_a_posted_output_must_be_a_test_output(self, authenticated_client, run_parts):
        body = {"test_run_id": str(run_parts.test_run_id), "test_id": str(run_parts.test_id)}

        old_shape = authenticated_client.post(
            "/test_results/", json={**body, "test_output": {"output": "hi"}}
        )
        stored_shape = authenticated_client.post(
            "/test_results/", json={**body, "test_output": reply("hi").dumped()}
        )

        assert old_shape.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert stored_shape.status_code == status.HTTP_200_OK, stored_shape.text

    def test_the_grid_keeps_only_each_messages_text(self, authenticated_client, run_parts):
        output = conversation(
            [{"input": "Hi", "output": "Hello", "context": ["doc"], "tool_calls": [{"n": 1}]}]
        ).dumped()
        body = {"test_run_id": str(run_parts.test_run_id), "test_id": str(run_parts.test_id)}
        posted = authenticated_client.post("/test_results/", json={**body, "test_output": output})
        assert posted.status_code == status.HTTP_200_OK, posted.text

        rows = authenticated_client.get(
            "/test_results/",
            params={"$filter": f"id eq '{posted.json()['id']}'", "strip_conversation": True},
        ).json()

        messages = rows[0]["test_output"]["messages"]
        assert [m["content"] for m in messages] == ["Hi", "Hello"]
        assert all("context" not in m and "tool_calls" not in m for m in messages)
        assert rows[0]["test_output"]["stop_reason"] == "script_ended"

    def test_a_result_posted_without_metrics_writes_none(
        self, authenticated_client, test_db, run_parts
    ):
        result_id = _post(authenticated_client, run_parts)

        assert _stored(test_db, result_id) == []


@pytest.mark.integration
def test_a_rescore_supersedes_the_run_it_rescored_on_the_trace(
    authenticated_client, test_db, test_organization, db_project, db_user, db_status, db_endpoint
):
    from datetime import timedelta as _delta

    from rhesis.backend.app.crud.metric_result import SubjectKey
    from rhesis.backend.app.services.metric_results import Subject, store_metric_results
    from tests.backend.crud.test_metric_result_crud import make_test_result

    trace_id, _ = _store_trace(test_db, str(test_organization.id), str(db_project.id))
    first, rescore = (
        make_test_result(
            test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
        )
        for _ in range(2)
    )
    for result, passed, at in ((first, False, 0), (rescore, True, 1)):
        subject = Subject(
            key=SubjectKey.for_test_result(result.id),
            organization_id=result.organization_id,
            project_id=result.project_id,
            occurred_at=datetime.now(timezone.utc) + _delta(minutes=at),
            test_run_id=result.test_run_id,
            trace_id=trace_id,
        )
        units = {"Refunds": {"is_successful": passed, "spans": [_unit(TOOL, passed)]}}
        store_metric_results(test_db, subject, units, {})
    test_db.commit()

    body = authenticated_client.get(
        f"/telemetry/traces/{trace_id}", params={"project_id": str(db_project.id)}
    ).json()

    nodes = {node["span_id"]: node for node in _walk(body["root_spans"])}
    assert [r["test_result_id"] for r in nodes[TOOL]["metric_results"]] == [str(rescore.id)]
    assert body["span_verdicts"] == {TOOL: "pass"}
    assert [r["test_result_id"] for r in body["trace_results"]] == [str(rescore.id)]
