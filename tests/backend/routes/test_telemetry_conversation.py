"""Tests for conversation_id support in telemetry routes.

Tests cover:
- Ingesting spans with conversation_id
- Filtering traces by conversation_id in list endpoint
- get_trace_id_for_conversation CRUD function
- Joining the turns that an app's processes send under trace ids of their own
"""

import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app import models
from rhesis.backend.app.constants import ENDPOINT_ID_SPAN_ATTRIBUTE, TestExecutionContext
from rhesis.backend.app.crud.telemetry import get_trace_id_for_conversation
from rhesis.backend.app.services.telemetry.ingest import _PRE_STORE_HOOKS
from rhesis.backend.app.services.telemetry.otlp.conversation_join import SDK_PRE_STORE_HOOK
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
        first = self._ingest_span(authenticated_client, project_id, conversation_id="conv-filter-A")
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
        # Both turns are on the first one's trace.
        [trace_item] = data["traces"]
        assert trace_item["conversation_id"] == "conv-filter-A"
        assert (trace_item["trace_id"], trace_item["span_count"]) == (first["trace_id"], 2)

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
        # Turns that name an endpoint aren't joined, so a conversation can have two traces.
        span_data["attributes"][ENDPOINT_ID_SPAN_ATTRIBUTE] = str(uuid.uuid4())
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


@pytest.mark.integration
class TestTurnsOfSeveralProcesses:
    """The SDK keeps one trace id per conversation, but only within a process."""

    @pytest.fixture(params=["endpoint", "test run"])
    def platform(self, request, db_test_run):
        """What the root of a turn that the platform runs names."""
        if request.param == "endpoint":
            return {ENDPOINT_ID_SPAN_ATTRIBUTE: str(uuid.uuid4())}
        return {TestExecutionContext.SpanAttributes.TEST_RUN_ID: str(db_test_run.id)}

    @pytest.fixture
    def turn(self, db_project):
        """A turn as the SDK sends it: its root, which names the conversation, and a child."""
        started = datetime.now(timezone.utc)

        def make(conversation_id, minute, trace_id=None, **attributes):
            spans = [TraceDataFactory.minimal_data(str(db_project.id)) for _ in range(2)]
            for span in spans:
                span["trace_id"] = trace_id or spans[0]["trace_id"]
                span["start_time"] = (started + timedelta(minutes=minute)).isoformat()
                span["end_time"] = (started + timedelta(minutes=minute, seconds=2)).isoformat()
            root, child = spans
            root.update(conversation_id=conversation_id, attributes=attributes)
            child["parent_span_id"] = root["span_id"]
            return spans

        return make

    @pytest.fixture
    def send(self, authenticated_client: TestClient):
        def post(*spans):
            response = authenticated_client.post("/telemetry/traces", json={"spans": list(spans)})
            assert response.status_code == status.HTTP_200_OK

        return post

    @pytest.fixture
    def stored(self, test_db, db_project):
        """The project's traces, each with the ids of its spans."""

        def read():
            # The request blanks this session's project GUC.
            scope_to_project(test_db, str(db_project.id))
            traces = defaultdict(set)
            for trace_id, span_id in test_db.query(models.Trace.trace_id, models.Trace.span_id):
                traces[trace_id].add(span_id)
            return dict(traces)

        return read

    @staticmethod
    def one_trace(*turns):
        """The first of these turns' trace, with the spans of all of them."""
        return {turns[0][0]["trace_id"]: {span["span_id"] for turn in turns for span in turn}}

    @pytest.mark.parametrize(
        "requests",
        [["1 1c", "2c", "2", "3", "3c"], ["3 3c", "2 2c", "1 1c"], ["3 1 2c 3c 1c 2"]],
        ids=["in order", "first turn last", "one request"],
    )
    def test_all_turns_share_the_first_ones_trace(self, turn, send, stored, test_db, requests):
        turns = [turn("chat-1", minute) for minute in (1, 2, 3)]
        names = {}
        for number, (root, child) in enumerate(turns, start=1):
            names |= {f"{number}": root, f"{number}c": child}

        for request in requests:
            send(*[names[name] for name in request.split()])

        assert stored() == self.one_trace(*turns)
        for span in test_db.query(models.Trace):
            [sent] = [s for turn in turns for s in turn if s["span_id"] == span.span_id]
            assert (span.source_trace_id or span.trace_id) == sent["trace_id"]

    def test_turns_the_platform_runs_keep_their_own_trace(self, turn, send, stored, platform):
        ran = [turn("chat-1", minute, **platform) for minute in (1, 3)]
        own = [turn("chat-1", minute) for minute in (2, 4)]

        for spans in (ran[0], own[0], ran[1], own[1]):
            send(*spans)

        assert stored() == {
            **self.one_trace(ran[0]),
            **self.one_trace(ran[1]),
            **self.one_trace(*own),
        }

    @pytest.mark.parametrize("together", [True, False], ids=["one request", "two requests"])
    def test_a_turn_sent_under_a_platform_turns_id_stays_there(
        self, turn, send, stored, platform, together
    ):
        first = turn("chat-1", 1)
        ran = turn("chat-1", 2, **platform)
        own = turn("chat-1", 3, trace_id=ran[0]["trace_id"])

        send(*first)
        for request in [[*ran, *own]] if together else [ran, own]:
            send(*request)

        assert stored() == {**self.one_trace(first), **self.one_trace(ran, own)}

    def test_no_turn_joins_a_trace_with_a_platform_turn(self, turn, send, stored, platform):
        ran = turn("chat-1", 1, **platform)
        own = turn("chat-1", 2, trace_id=ran[0]["trace_id"])
        elsewhere = turn("chat-1", 3)

        send(*ran, *own)
        send(*elsewhere)

        assert stored() == {**self.one_trace(ran, own), **self.one_trace(elsewhere)}

    def test_a_conversation_split_before_the_join_comes_together(
        self, turn, send, stored, test_db, monkeypatch
    ):
        first, second, third = [turn("chat-1", minute) for minute in (1, 2, 3)]
        fourth = turn("chat-1", 4, trace_id=second[0]["trace_id"])

        with monkeypatch.context() as before_the_join:
            before_the_join.setitem(_PRE_STORE_HOOKS, SDK_PRE_STORE_HOOK, lambda *_: None)
            send(*first)
            send(*second)
        assert stored() == {**self.one_trace(first), **self.one_trace(second)}
        # A test is one transaction, so both got the same created_at.
        test_db.query(models.Trace).filter_by(trace_id=second[0]["trace_id"]).update(
            {"created_at": datetime.now(timezone.utc) + timedelta(seconds=10)}
        )

        send(*third)
        assert stored() == {**self.one_trace(first, third), **self.one_trace(second)}
        # The second process's next turn takes its earlier one along.
        send(*fourth)
        assert stored() == self.one_trace(first, second, third, fourth)

    @pytest.mark.parametrize("order", [(0, 1), (1, 0)], ids=["turn first", "child first"])
    def test_only_a_root_ties_a_trace_to_a_conversation(self, turn, send, stored, order):
        # A child can name one of its own, such as a chat that a batch job reads.
        chat, job = turn("chat-1", 1), turn(None, 2)
        job[1]["conversation_id"] = "chat-1"

        for index in order:
            send(*(chat, job)[index])

        assert stored() == {**self.one_trace(chat), **self.one_trace(job)}
