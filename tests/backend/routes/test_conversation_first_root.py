"""A conversation's results live on its first root span only.

The conversation evaluation used to copy its results and verdict onto every span of the
trace, because the traces list filtered on each span's own status. Now they are written to
the first root, and the list and the trace detail read the verdict from there.
"""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app.constants import TraceMetricsSection
from rhesis.backend.app.crud.telemetry import update_trace_conversation_metrics
from rhesis.backend.app.services.metric_results import store_trace_rows
from tests.backend.routes.test_annotations import _ensure_pass_fail_statuses, _project_scope
from tests.backend.routes.test_annotations_by_trace_id import _span

CONVERSATION = {"metrics": {"Goal reached": {"is_successful": False, "reason": "gave up"}}}


def _evaluated_conversation(test_db, project_id, organization_id, fail_status):
    """Two turns and a child span, with the conversation judged Fail. The child's clock
    runs a little behind its parent's, so the earliest span is not the first root."""
    hex_id = uuid.uuid4().hex
    start = datetime.now(timezone.utc) - timedelta(minutes=5)
    first = _span(project_id, organization_id, trace_id=hex_id, start=start, conversation_id=hex_id)
    child = _span(
        project_id,
        organization_id,
        trace_id=hex_id,
        start=start - timedelta(milliseconds=5),
        parent_span_id=first.span_id,
        name="ai.tool.invoke",
    )
    latest = _span(
        project_id,
        organization_id,
        trace_id=hex_id,
        start=start + timedelta(minutes=1),
        conversation_id=hex_id,
    )
    test_db.add_all([first, child, latest])
    test_db.commit()
    store_trace_rows(test_db, first, None, CONVERSATION["metrics"], [])
    update_trace_conversation_metrics(
        test_db,
        first,
        CONVERSATION,
        status_id=str(fail_status.id),
        execution="ok",
        verdict="fail",
    )
    return hex_id, first, child, latest


def _list(client, project_id, **params):
    response = client.get("/telemetry/traces", params={"project_id": project_id, **params})
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()["traces"]


def _nodes(nodes):
    for node in nodes:
        yield node
        yield from _nodes(node["children"])


class TestConversationVerdictOnTheFirstRoot:
    def test_the_list_filters_by_the_conversation_verdict(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        _, fail_status = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        project_id = str(db_project.id)
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            hex_id, *_ = _evaluated_conversation(
                test_db, db_project.id, test_organization.id, fail_status
            )

            failed = _list(authenticated_client, project_id, trace_metrics_status="Fail")
            rows = [r for r in failed if r["trace_id"] == hex_id]
            assert len(rows) == 1
            assert (rows[0]["trace_metrics_status"], rows[0]["verdict"]) == ("Fail", "fail")

            passed = _list(authenticated_client, project_id, trace_metrics_status="Pass")
            assert hex_id not in {r["trace_id"] for r in passed}

    def test_every_span_lists_with_its_traces_verdict(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        """Listing spans, the filter still finds the child and the later turn, though only
        the first root carries the verdict now."""
        _, fail_status = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        project_id = str(db_project.id)
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            hex_id, *_ = _evaluated_conversation(
                test_db, db_project.id, test_organization.id, fail_status
            )

            rows = [
                r
                for r in _list(
                    authenticated_client,
                    project_id,
                    trace_metrics_status="Fail",
                    root_spans_only="false",
                )
                if r["trace_id"] == hex_id
            ]
            assert len(rows) == 3
            assert {(r["trace_metrics_status"], r["verdict"]) for r in rows} == {("Fail", "fail")}

            passed = _list(
                authenticated_client,
                project_id,
                trace_metrics_status="Pass",
                root_spans_only="false",
            )
            assert hex_id not in {r["trace_id"] for r in passed}

    def test_the_trace_view_shows_the_result_once(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        _, fail_status = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            hex_id, first, _, _ = _evaluated_conversation(
                test_db, db_project.id, test_organization.id, fail_status
            )

            response = authenticated_client.get(
                f"/telemetry/traces/{hex_id}", params={"project_id": str(db_project.id)}
            )
            assert response.status_code == status.HTTP_200_OK, response.text
            body = response.json()

        carrying = [
            node
            for node in _nodes(body["root_spans"])
            if (node.get("trace_metrics") or {}).get(TraceMetricsSection.CONVERSATION.value)
        ]
        assert [node["span_id"] for node in carrying] == [first.span_id]
        assert [row["metric_name"] for row in body["trace_results"]] == ["Goal reached"]
        assert not any(node["metric_results"] for node in _nodes(body["root_spans"]))
        # The verdict comes from the first root, not whichever span sorts first.
        assert (body["trace_metrics_status"], body["verdict"]) == ("Fail", "fail")


class TestARootlessTrace:
    def test_the_list_and_the_trace_view_agree_it_has_no_verdict(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        """A trace whose root never arrived has no first root, so neither view takes a
        verdict from one of its spans."""
        _, fail_status = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        project_id = str(db_project.id)
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            hex_id = uuid.uuid4().hex
            orphan = _span(
                db_project.id, test_organization.id, trace_id=hex_id, parent_span_id="a" * 16
            )
            orphan.trace_metrics_status_id = fail_status.id
            orphan.execution = "ok"
            orphan.verdict = "fail"
            test_db.add(orphan)
            test_db.commit()

            listed = [
                r
                for r in _list(authenticated_client, project_id, root_spans_only="false")
                if r["trace_id"] == hex_id
            ]
            failed = _list(
                authenticated_client,
                project_id,
                trace_metrics_status="Fail",
                root_spans_only="false",
            )
            response = authenticated_client.get(
                f"/telemetry/traces/{hex_id}", params={"project_id": project_id}
            )
            assert response.status_code == status.HTTP_200_OK, response.text
            body = response.json()

        assert [(r["trace_metrics_status"], r["verdict"]) for r in listed] == [(None, None)]
        assert hex_id not in {r["trace_id"] for r in failed}
        assert (body["trace_metrics_status"], body["verdict"]) == (None, None)
