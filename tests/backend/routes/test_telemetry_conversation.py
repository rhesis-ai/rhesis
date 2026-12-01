"""Tests for conversation_id support in telemetry routes.

Tests cover:
- Ingesting spans with conversation_id
- Filtering traces by conversation_id in list endpoint
- get_trace_id_for_conversation CRUD function
"""

import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app.constants import ENDPOINT_ID_SPAN_ATTRIBUTE
from rhesis.backend.app.crud.telemetry import get_trace_id_for_conversation
from tests.backend.fixtures.rls import scope_to_project
from tests.backend.routes.fixtures.data_factories import TraceDataFactory


@pytest.mark.integration
class TestConversationTraceIngestion:
    """Test ingesting traces with conversation_id."""

    def test_ingest_span_with_conversation_id(self, authenticated_client: TestClient, db_project):
        """Span with conversation_id is accepted."""
        span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        span_data["conversation_id"] = "session-abc-123"

        response = authenticated_client.post("/telemetry/traces", json={"spans": [span_data]})

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"
        assert data["span_count"] == 1

    def test_ingest_span_without_conversation_id(
        self, authenticated_client: TestClient, db_project
    ):
        """Span without conversation_id is still accepted (field is nullable)."""
        span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        span_data.pop("conversation_id", None)

        response = authenticated_client.post("/telemetry/traces", json={"spans": [span_data]})

        assert response.status_code == status.HTTP_200_OK

    def test_ingest_multiple_spans_same_conversation(
        self, authenticated_client: TestClient, db_project
    ):
        """Multiple spans sharing a conversation_id and trace_id are accepted."""
        project_id = str(db_project.id)
        spans = TraceDataFactory.batch_data(count=3, same_trace=True, project_id=project_id)
        for span in spans:
            span["conversation_id"] = "multi-turn-session"

        response = authenticated_client.post("/telemetry/traces", json={"spans": spans})

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["span_count"] == 3


@pytest.mark.integration
class TestConversationTraceFiltering:
    """Test filtering traces by conversation_id in the list endpoint."""

    def _ingest_span(self, client, project_id, conversation_id=None, trace_id=None):
        """Helper to ingest a single span and return the span data."""
        span_data = TraceDataFactory.minimal_data(project_id=project_id)
        if conversation_id:
            span_data["conversation_id"] = conversation_id
        if trace_id:
            span_data["trace_id"] = trace_id
        resp = client.post("/telemetry/traces", json={"spans": [span_data]})
        assert resp.status_code == status.HTTP_200_OK
        return span_data

    def test_filter_by_conversation_id(self, authenticated_client: TestClient, db_project):
        """Listing traces with conversation_id filter returns only matching traces."""
        project_id = str(db_project.id)

        # Ingest spans with different conversation_ids
        self._ingest_span(authenticated_client, project_id, conversation_id="conv-filter-A")
        self._ingest_span(authenticated_client, project_id, conversation_id="conv-filter-B")
        self._ingest_span(authenticated_client, project_id, conversation_id="conv-filter-A")

        # Filter by conversation_id=conv-filter-A
        response = authenticated_client.get(
            "/telemetry/traces",
            params={
                "project_id": project_id,
                "conversation_id": "conv-filter-A",
            },
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["total"] >= 2
        for trace_item in data["traces"]:
            assert trace_item["conversation_id"] == "conv-filter-A"

    def test_filter_nonexistent_conversation_returns_empty(
        self, authenticated_client: TestClient, db_project
    ):
        """Filtering by a non-existent conversation_id returns zero results."""
        response = authenticated_client.get(
            "/telemetry/traces",
            params={
                "project_id": str(db_project.id),
                "conversation_id": "does-not-exist-xyz",
            },
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["total"] == 0
        assert data["traces"] == []

    def test_conversation_id_in_trace_detail(self, authenticated_client: TestClient, db_project):
        """Trace detail response includes conversation_id."""
        project_id = str(db_project.id)
        span_data = self._ingest_span(
            authenticated_client,
            project_id,
            conversation_id="conv-detail-test",
        )

        # Get the trace detail
        response = authenticated_client.get(
            f"/telemetry/traces/{span_data['trace_id']}",
            params={"project_id": project_id},
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["conversation_id"] == "conv-detail-test"


@pytest.mark.integration
class TestGetTraceIdForConversation:
    """Test the CRUD function get_trace_id_for_conversation."""

    def _ingest_and_get_db(self, client, project_id, conversation_id, trace_id=None):
        """Ingest a span and return its trace_id."""
        span_data = TraceDataFactory.minimal_data(project_id=project_id)
        span_data["conversation_id"] = conversation_id
        if trace_id:
            span_data["trace_id"] = trace_id
        resp = client.post("/telemetry/traces", json={"spans": [span_data]})
        assert resp.status_code == status.HTTP_200_OK
        return span_data["trace_id"]

    def test_returns_trace_id_for_existing_conversation(
        self, authenticated_client: TestClient, db_project, test_db
    ):
        """Returns the trace_id for an existing conversation."""
        project_id = str(db_project.id)
        conversation_id = "crud-test-conv-1"

        ingested_trace_id = self._ingest_and_get_db(
            authenticated_client, project_id, conversation_id
        )

        # The request teardown blanks this session's project GUC, and
        # project_isolation is RESTRICTIVE, so the read below sees nothing
        # until the project is scoped again.
        scope_to_project(test_db, project_id)

        org_id = str(db_project.organization_id)
        result = get_trace_id_for_conversation(
            db=test_db,
            conversation_id=conversation_id,
            project_id=project_id,
            organization_id=org_id,
        )

        assert result == ingested_trace_id

    def test_returns_none_for_unknown_conversation(self, db_project, test_db):
        """Returns None when no trace exists for the conversation."""
        result = get_trace_id_for_conversation(
            db=test_db,
            conversation_id="nonexistent-conv",
            project_id=str(db_project.id),
            organization_id=str(db_project.organization_id),
        )

        assert result is None

    def test_returns_earliest_trace_id(self, authenticated_client: TestClient, db_project, test_db):
        """When multiple traces exist for a conversation, returns the earliest."""
        from datetime import datetime, timedelta, timezone

        from rhesis.backend.app import models

        project_id = str(db_project.id)
        conversation_id = "crud-test-earliest"

        # Ingest two spans with same conversation but different trace_ids
        first_trace_id = self._ingest_and_get_db(authenticated_client, project_id, conversation_id)
        second_trace_id = self._ingest_and_get_db(authenticated_client, project_id, conversation_id)

        # Requests blank this session's project GUC; the UPDATEs and the read
        # below are all filtered by the RESTRICTIVE project_isolation policy.
        scope_to_project(test_db, project_id)

        # Trace.created_at is a server-side `now()` default, which Postgres scopes
        # to the current transaction, not the statement. Both inserts above run
        # inside this test's single SAVEPOINT-wrapped transaction (see test_db),
        # so they land with an identical created_at and "earliest" becomes
        # ambiguous. Pin distinct timestamps explicitly so the ordering this test
        # actually exercises is deterministic.
        now = datetime.now(timezone.utc)
        test_db.query(models.Trace).filter(models.Trace.trace_id == first_trace_id).update(
            {"created_at": now - timedelta(seconds=10)}
        )
        test_db.query(models.Trace).filter(models.Trace.trace_id == second_trace_id).update(
            {"created_at": now}
        )
        test_db.flush()

        org_id = str(db_project.organization_id)
        result = get_trace_id_for_conversation(
            db=test_db,
            conversation_id=conversation_id,
            project_id=project_id,
            organization_id=org_id,
        )

        # Should be the first one ingested (earliest created_at)
        assert result == first_trace_id


@pytest.mark.integration
class TestConversationTraceOfEndpoint:
    """Two endpoints that return the same conversation id keep their own traces."""

    @pytest.fixture
    def turn(self, authenticated_client: TestClient, db_project, test_db):
        project_id = str(db_project.id)

        def ingest(conversation_id, endpoint_id=None, parent_span_id=None, trace_id=None):
            span = TraceDataFactory.minimal_data(project_id=project_id)
            span["conversation_id"] = conversation_id
            if endpoint_id:
                span["attributes"][ENDPOINT_ID_SPAN_ATTRIBUTE] = str(endpoint_id)
            if parent_span_id:
                span["parent_span_id"] = parent_span_id
            if trace_id:
                span["trace_id"] = trace_id
            resp = authenticated_client.post("/telemetry/traces", json={"spans": [span]})
            assert resp.status_code == status.HTTP_200_OK
            # The request blanks this session's project GUC.
            scope_to_project(test_db, project_id)
            return span

        return ingest

    @pytest.fixture
    def lookup(self, db_project, test_db):
        def find(conversation_id, endpoint_id=None):
            return get_trace_id_for_conversation(
                db=test_db,
                conversation_id=conversation_id,
                project_id=str(db_project.id),
                organization_id=str(db_project.organization_id),
                endpoint_id=endpoint_id,
            )

        return find

    def test_any_form_of_the_endpoint_id_finds_the_trace(self, turn, lookup):
        # Writers store str(UUID): lowercase and hyphenated.
        endpoint_a = uuid.uuid4()
        conversation_id = f"form-{uuid.uuid4().hex[:8]}"
        trace = turn(conversation_id, endpoint_a)["trace_id"]

        assert lookup(conversation_id, endpoint_a) == trace
        assert lookup(conversation_id, str(endpoint_a).upper()) == trace
        assert lookup(conversation_id, endpoint_a.hex) == trace

    def test_two_endpoints_same_conversation_id_two_traces(self, turn, lookup):
        endpoint_a, endpoint_b = uuid.uuid4(), uuid.uuid4()
        conversation_id = f"shared-{uuid.uuid4().hex[:8]}"
        trace_a = turn(conversation_id, endpoint_a)["trace_id"]

        # Endpoint B's first turn finds no trace of its own, so it starts one.
        assert lookup(conversation_id, endpoint_b) is None
        trace_b = turn(conversation_id, endpoint_b)["trace_id"]

        assert trace_a != trace_b
        assert lookup(conversation_id, endpoint_a) == trace_a
        assert lookup(conversation_id, endpoint_b) == trace_b

    def test_same_endpoint_same_conversation_id_one_trace(self, turn, lookup):
        endpoint_a = uuid.uuid4()
        conversation_id = f"own-{uuid.uuid4().hex[:8]}"
        first = turn(conversation_id, endpoint_a)

        # The second turn joins the first turn's trace.
        assert lookup(conversation_id, endpoint_a) == first["trace_id"]
        turn(conversation_id, parent_span_id=first["span_id"], trace_id=first["trace_id"])

        assert lookup(conversation_id, endpoint_a) == first["trace_id"]

    def test_a_trace_naming_no_endpoint_is_not_found_with_one(self, turn, lookup):
        conversation_id = f"unnamed-{uuid.uuid4().hex[:8]}"
        unnamed = turn(conversation_id)["trace_id"]

        assert lookup(conversation_id, uuid.uuid4()) is None
        assert lookup(conversation_id) == unnamed

    def test_a_stamped_trace_is_skipped_however_many_turns_it_has(self, turn, lookup):
        # Every turn root names endpoint A, so B starts its own trace.
        conversation_id = f"long-{uuid.uuid4().hex[:8]}"
        endpoint_a = uuid.uuid4()
        first = turn(conversation_id, endpoint_a)
        for _ in range(3):
            turn(conversation_id, endpoint_a, trace_id=first["trace_id"])
            turn(conversation_id, parent_span_id=first["span_id"], trace_id=first["trace_id"])

        assert lookup(conversation_id, uuid.uuid4()) is None
        assert lookup(conversation_id, endpoint_a) == first["trace_id"]

    def test_without_an_endpoint_any_trace_of_the_conversation_counts(self, turn, lookup):
        conversation_id = f"any-{uuid.uuid4().hex[:8]}"
        traces = {turn(conversation_id, uuid.uuid4())["trace_id"] for _ in range(2)}

        assert lookup(conversation_id) in traces
