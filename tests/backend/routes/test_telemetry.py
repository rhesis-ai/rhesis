"""
Tests for telemetry router in rhesis.backend.app.routers.telemetry

This module tests the OpenTelemetry trace ingestion endpoints including:
- Trace batch ingestion
- Authentication and validation
- Error handling
- Project access control
"""

from contextlib import contextmanager

import pytest
from faker import Faker
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app import dependencies, models
from rhesis.backend.app.constants import AISpanAttributes
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.project_membership import ProjectMembership
from rhesis.backend.app.routers import telemetry_intake
from rhesis.backend.app.services.telemetry import admission
from rhesis.backend.jobs.telemetry import ingest as ingest_jobs
from tests.backend.fixtures.rls import scope_to_project
from tests.backend.routes.fixtures.data_factories import TraceDataFactory

fake = Faker()


@pytest.mark.integration
class TestTraceIngestion:
    """Test trace ingestion functionality"""

    def test_ingest_single_span_success(self, authenticated_client: TestClient, db_project):
        """Test ingesting a single span successfully"""
        span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"
        assert data["span_count"] == 1
        assert data["trace_id"] == span_data["trace_id"]

    def test_ingest_multiple_spans_success(self, authenticated_client: TestClient, db_project):
        """Test ingesting multiple spans in one batch"""
        spans_data = TraceDataFactory.batch_data(
            count=3, same_trace=True, project_id=str(db_project.id)
        )

        trace_batch = {"spans": spans_data}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"
        assert data["span_count"] == 3
        # All spans should have the same trace_id
        assert data["trace_id"] == spans_data[0]["trace_id"]

    def test_ingest_span_with_events(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with events (prompts, completions)"""
        span_data = TraceDataFactory.sample_data(with_events=True, project_id=str(db_project.id))

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"
        assert len(span_data["events"]) == 2  # prompt and completion

    def test_ingest_span_with_error_status(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with error status"""
        span_data = TraceDataFactory.sample_data(with_error=True, project_id=str(db_project.id))

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"
        assert span_data["status_code"] == "ERROR"

    def test_ingest_nested_spans(self, authenticated_client: TestClient, db_project):
        """Test ingesting parent and child spans"""
        project_id = str(db_project.id)
        parent_span = TraceDataFactory.sample_data(with_parent=False, project_id=project_id)
        child_span = TraceDataFactory.sample_data(with_parent=True, project_id=project_id)

        # Make child belong to parent's trace
        child_span["trace_id"] = parent_span["trace_id"]
        child_span["parent_span_id"] = parent_span["span_id"]
        child_span["project_id"] = parent_span["project_id"]

        trace_batch = {"spans": [parent_span, child_span]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"
        assert data["span_count"] == 2


@pytest.mark.integration
class TestTraceValidation:
    """Test trace validation and error handling"""

    def test_ingest_empty_batch(self, authenticated_client: TestClient):
        """Test ingesting empty batch fails validation"""
        trace_batch = {"spans": []}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_ingest_invalid_trace_id(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with invalid trace_id format"""
        span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        span_data["trace_id"] = "invalid"  # Too short

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_ingest_invalid_span_id(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with invalid span_id format"""
        span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        span_data["span_id"] = "short"  # Too short

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_ingest_invalid_timestamps(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with end_time before start_time"""
        span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        # Swap start and end times
        span_data["start_time"], span_data["end_time"] = (
            span_data["end_time"],
            span_data["start_time"],
        )

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_ingest_missing_required_fields(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with missing required fields"""
        span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        del span_data["trace_id"]  # Remove required field

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


@pytest.mark.integration
class TestTraceAuthentication:
    """Test authentication and authorization for trace ingestion"""

    def test_ingest_without_authentication(self, client: TestClient):
        """Test ingesting trace without authentication fails"""
        span_data = TraceDataFactory.minimal_data()
        trace_batch = {"spans": [span_data]}

        response = client.post("/telemetry/traces", json=trace_batch)

        # Should fail authentication
        assert response.status_code in [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN]

    def test_ingest_with_valid_authentication(self, authenticated_client: TestClient, db_project):
        """Test ingesting trace with valid authentication succeeds"""
        span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK


@pytest.mark.integration
class TestTraceIngestLimits:
    """Span count cap, broker outage and resends on the SDK route."""

    def _limit(self, monkeypatch, **changes):
        limits = telemetry_intake.settings().model_copy(update=changes)
        monkeypatch.setattr(telemetry_intake, "settings", lambda: limits)

    def test_too_many_spans(self, authenticated_client: TestClient, monkeypatch, db_project):
        self._limit(monkeypatch, max_spans_per_request=2)
        spans = TraceDataFactory.batch_data(count=3, same_trace=True, project_id=str(db_project.id))

        response = authenticated_client.post("/telemetry/traces", json={"spans": spans})

        assert response.status_code == status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
        assert "retry-after" not in response.headers

    def test_broker_down_answers_503(
        self, authenticated_client: TestClient, monkeypatch, db_project
    ):
        def broken(*_args):
            raise ConnectionError("redis is down")

        monkeypatch.setattr(ingest_jobs, "enqueue_ingest", broken)
        span = TraceDataFactory.minimal_data(project_id=str(db_project.id))

        response = authenticated_client.post("/telemetry/traces", json={"spans": [span]})

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.headers["retry-after"] == "30"

    def test_resent_batch_is_stored_once(
        self, authenticated_client: TestClient, test_db, db_project
    ):
        spans = TraceDataFactory.batch_data(count=3, same_trace=True, project_id=str(db_project.id))

        for _ in range(2):
            response = authenticated_client.post("/telemetry/traces", json={"spans": spans})
            assert response.status_code == status.HTTP_200_OK

        scope_to_project(test_db, db_project.id)
        rows = test_db.query(models.Trace).filter(models.Trace.trace_id == spans[0]["trace_id"])
        assert rows.count() == 3

    def test_a_busy_process_refuses_before_authenticating(self, client: TestClient, monkeypatch):
        self._limit(monkeypatch, max_concurrent_requests=1)
        monkeypatch.setattr(admission.inflight, "requests", 1)

        response = client.post(
            "/telemetry/traces",
            json={"spans": []},
            headers={"Authorization": "Bearer rh-not-a-token"},
        )

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.headers["retry-after"] == "30"

    def test_test_context_of_the_wrong_type_is_stored_without_it(
        self, authenticated_client: TestClient, test_db, db_project, inline_trace_ingest
    ):
        span = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        span["attributes"] = {
            "rhesis.test.run_id": ["not", "a", "uuid"],
            "rhesis.test.result_id": 42,
            "rhesis.test.test_configuration_id": {"id": "x"},
        }

        response = authenticated_client.post("/telemetry/traces", json={"spans": [span]})

        assert response.status_code == status.HTTP_200_OK
        scope_to_project(test_db, db_project.id)
        row = test_db.query(models.Trace).filter(models.Trace.trace_id == span["trace_id"]).one()
        assert row.test_run_id is None and row.test_result_id is None
        assert row.attributes["rhesis.test.run_id"] == ["not", "a", "uuid"]

    @pytest.mark.parametrize("value", ["not a trace id", "a" * 33, "\x00" * 32, ["a" * 32], 42])
    def test_a_source_that_is_no_trace_id_is_stored_without_it(
        self, authenticated_client: TestClient, test_db, db_project, inline_trace_ingest, value
    ):
        span = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        span["attributes"] = {AISpanAttributes.SOURCE_TRACE_ID: value}

        response = authenticated_client.post("/telemetry/traces", json={"spans": [span]})

        assert response.status_code == status.HTTP_200_OK
        scope_to_project(test_db, db_project.id)
        row = test_db.query(models.Trace).filter(models.Trace.trace_id == span["trace_id"]).one()
        assert row.source_trace_id is None

    def test_a_trace_opens_by_its_id_whatever_another_span_names_as_its_source(
        self, authenticated_client: TestClient, db_project, inline_trace_ingest
    ):
        project_id = str(db_project.id)
        span, other = (TraceDataFactory.minimal_data(project_id=project_id) for _ in range(2))
        other["attributes"] = {AISpanAttributes.SOURCE_TRACE_ID: span["trace_id"]}
        authenticated_client.post("/telemetry/traces", json={"spans": [span, other]})

        response = authenticated_client.get(
            f"/telemetry/traces/{span['trace_id']}", params={"project_id": project_id}
        )

        assert response.json()["trace_id"] == span["trace_id"]


@pytest.mark.integration
class TestLookupSpanCrossProject:
    """A span whose trace lives in a project other than the caller's active
    one must still resolve via /telemetry/spans/{id}/lookup, not silently
    404 under project_isolation RLS (same root cause as routers/resolve.py).
    """

    @pytest.fixture(autouse=True)
    def project_check_uses_test_db(self, test_db, monkeypatch):
        """The X-Project-Id check opens its own session, which can't see this test's
        uncommitted membership row; an API token's header is checked strictly."""

        @contextmanager
        def _fake(*_args, **_kwargs):
            yield test_db

        monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _fake)

    def test_lookup_span_in_other_member_project(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        db_user,
        db_owner_user,
        db_status,
        db_project,
        authenticated_user_id,
    ):
        other_project = Project(
            name="Telemetry Other Project",
            description=fake.text(max_nb_chars=60),
            icon="📡",
            is_active=True,
            user_id=db_user.id,
            owner_id=db_owner_user.id,
            organization_id=test_organization.id,
            status_id=db_status.id,
        )
        test_db.add(other_project)
        test_db.flush()
        test_db.add(
            ProjectMembership(
                project_id=other_project.id,
                user_id=authenticated_user_id,
                organization_id=test_organization.id,
            )
        )
        test_db.flush()

        other_project_id = str(other_project.id)

        span_data = TraceDataFactory.minimal_data(project_id=other_project_id)
        ingest_response = authenticated_client.post(
            "/telemetry/traces",
            json={"spans": [span_data]},
            headers={"X-Project-Id": other_project_id},
        )
        assert ingest_response.status_code == status.HTTP_200_OK

        # The request left this session's project GUC blank, and
        # project_isolation is RESTRICTIVE, so scope to the span's own project
        # to read it back.
        scope_to_project(test_db, other_project_id)
        span_row_id = str(
            test_db.query(models.Trace)
            .filter(models.Trace.trace_id == span_data["trace_id"])
            .one()
            .id
        )

        # Active scope is db_project — a different project than the span's own.
        # Route tests take the GUC from the shared session, not the header, so
        # set it here for the cross-project case to be the thing under test.
        scope_to_project(test_db, db_project.id)
        response = authenticated_client.get(
            f"/telemetry/spans/{span_row_id}/lookup",
            headers={"X-Project-Id": str(db_project.id)},
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["trace_id"] == span_data["trace_id"]
        assert data["project_id"] == other_project_id

    def test_lookup_span_not_found(self, authenticated_client: TestClient):
        response = authenticated_client.get(
            "/telemetry/spans/123e4567-e89b-12d3-a456-426614174000/lookup"
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.integration
class TestIngestProjectRule:
    """The token or X-Project-Id scope wins; without one, each span's own project."""

    @pytest.fixture(autouse=True)
    def project_check_uses_test_db(self, test_db, monkeypatch):
        @contextmanager
        def _fake(*_args, **_kwargs):
            yield test_db

        monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _fake)

    @pytest.fixture
    def other_project_id(
        self, test_db, test_organization, db_user, db_owner_user, db_status, authenticated_user_id
    ):
        project = Project(
            name="Ingest Rule Project",
            description=fake.text(max_nb_chars=60),
            is_active=True,
            user_id=db_user.id,
            owner_id=db_owner_user.id,
            organization_id=test_organization.id,
            status_id=db_status.id,
        )
        test_db.add(project)
        test_db.flush()
        test_db.add(
            ProjectMembership(
                project_id=project.id,
                user_id=authenticated_user_id,
                organization_id=test_organization.id,
            )
        )
        test_db.flush()
        return str(project.id)

    def _project_of(self, test_db, project_id, trace_id):
        scope_to_project(test_db, project_id)
        found = (
            test_db.query(models.Trace.project_id)
            .filter(models.Trace.trace_id == trace_id)
            .scalar()
        )
        return str(found) if found else None

    def test_the_header_scope_wins_over_the_spans_project(
        self, authenticated_client, test_db, db_project, other_project_id
    ):
        span = TraceDataFactory.minimal_data(project_id=other_project_id)

        response = authenticated_client.post(
            "/telemetry/traces",
            json={"spans": [span]},
            headers={"X-Project-Id": str(db_project.id)},
        )

        assert response.status_code == status.HTTP_200_OK
        assert self._project_of(test_db, str(db_project.id), span["trace_id"]) == str(db_project.id)
        assert self._project_of(test_db, other_project_id, span["trace_id"]) is None

    def test_without_a_scope_a_batch_is_split_by_project(
        self, authenticated_client, test_db, db_project, other_project_id
    ):
        first = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        second = TraceDataFactory.minimal_data(project_id=other_project_id)

        response = authenticated_client.post("/telemetry/traces", json={"spans": [first, second]})

        assert response.status_code == status.HTTP_200_OK
        assert self._project_of(test_db, str(db_project.id), first["trace_id"]) == str(
            db_project.id
        )
        assert self._project_of(test_db, other_project_id, second["trace_id"]) == other_project_id


@pytest.mark.integration
class TestTraceEdgeCases:
    """Test edge cases and boundary conditions"""

    def test_ingest_span_with_large_attributes(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with large attribute payload"""
        span_data = TraceDataFactory.edge_case_data("large_attributes")
        span_data["project_id"] = str(db_project.id)

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"

    def test_ingest_minimal_span(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with only required fields"""
        span_data = TraceDataFactory.edge_case_data("minimal")
        span_data["project_id"] = str(db_project.id)

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"

    def test_ingest_span_with_unicode_content(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with unicode characters"""
        span_data = TraceDataFactory.sample_data(project_id=str(db_project.id))
        span_data["attributes"]["user_input"] = "Hello 世界 🌍"

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"

    def test_ingest_span_with_empty_attributes(self, authenticated_client: TestClient, db_project):
        """Test ingesting span with empty attributes"""
        span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))
        span_data["attributes"] = {}

        trace_batch = {"spans": [span_data]}

        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"

    def test_ingest_different_environments(self, authenticated_client: TestClient, db_project):
        """Test ingesting spans from different environments"""
        for environment in ["development", "staging", "production"]:
            span_data = TraceDataFactory.minimal_data(project_id=str(db_project.id))
            span_data["environment"] = environment

            trace_batch = {"spans": [span_data]}

            response = authenticated_client.post("/telemetry/traces", json=trace_batch)

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["status"] == "received"


@pytest.mark.unit
class TestTraceDataFactory:
    """Test the TraceDataFactory itself"""

    def test_minimal_data_has_required_fields(self):
        """Test minimal_data generates all required fields"""
        data = TraceDataFactory.minimal_data()

        required_fields = [
            "trace_id",
            "span_id",
            "project_id",
            "environment",
            "span_name",
            "span_kind",
            "start_time",
            "end_time",
            "status_code",
        ]

        for field in required_fields:
            assert field in data, f"Missing required field: {field}"

    def test_sample_data_has_attributes(self):
        """Test sample_data includes attributes"""
        data = TraceDataFactory.sample_data()

        assert "attributes" in data
        assert len(data["attributes"]) > 0
        assert "ai.operation.type" in data["attributes"]

    def test_batch_data_same_trace(self):
        """Test batch_data with same_trace=True"""
        spans = TraceDataFactory.batch_data(count=5, same_trace=True)

        assert len(spans) == 5
        # All spans should have the same trace_id
        trace_ids = {span["trace_id"] for span in spans}
        assert len(trace_ids) == 1

    def test_batch_data_different_traces(self):
        """Test batch_data with same_trace=False"""
        spans = TraceDataFactory.batch_data(count=5, same_trace=False)

        assert len(spans) == 5
        # All spans should have different trace_ids
        trace_ids = {span["trace_id"] for span in spans}
        assert len(trace_ids) == 5

    def test_trace_id_format(self):
        """Test trace_id is 32-character hex string"""
        data = TraceDataFactory.minimal_data()

        assert len(data["trace_id"]) == 32
        assert all(c in "0123456789abcdef" for c in data["trace_id"])

    def test_span_id_format(self):
        """Test span_id is 16-character hex string"""
        data = TraceDataFactory.minimal_data()

        assert len(data["span_id"]) == 16
        assert all(c in "0123456789abcdef" for c in data["span_id"])


@pytest.mark.integration
class TestTraceJSONSerialization:
    """Test that trace ingestion properly handles JSON serialization."""

    def test_ingest_span_with_datetime_fields(self, authenticated_client: TestClient, db_project):
        """Test that datetime fields are properly handled in trace ingestion."""
        from datetime import datetime, timezone

        # Create span data with explicit datetime objects
        now = datetime.now(timezone.utc)
        span_data = {
            "trace_id": "a" * 32,
            "span_id": "b" * 16,
            "project_id": str(db_project.id),
            "environment": "development",
            "span_name": "function.test",
            "span_kind": "INTERNAL",
            "start_time": now.isoformat(),
            "end_time": now.isoformat(),
            "status_code": "OK",
            "attributes": {},
            "events": [],
            "links": [],
            "resource": {},
        }

        trace_batch = {"spans": [span_data]}

        # This should not raise JSON serialization errors
        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"
        assert data["span_count"] == 1

    def test_ingest_span_with_events_containing_datetime(
        self, authenticated_client: TestClient, db_project
    ):
        """Test that span events with datetime timestamps are properly handled."""
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        span_data = {
            "trace_id": "c" * 32,
            "span_id": "d" * 16,
            "project_id": str(db_project.id),
            "environment": "development",
            "span_name": "ai.llm.invoke",
            "span_kind": "INTERNAL",
            "start_time": now.isoformat(),
            "end_time": now.isoformat(),
            "status_code": "OK",
            "attributes": {"ai.operation.type": "llm.invoke"},
            "events": [
                {
                    "name": "ai.prompt",
                    "timestamp": now.isoformat(),
                    "attributes": {"text": "test prompt"},
                }
            ],
            "links": [],
            "resource": {},
        }

        trace_batch = {"spans": [span_data]}

        # This should not raise JSON serialization errors
        response = authenticated_client.post("/telemetry/traces", json=trace_batch)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"


@pytest.mark.integration
class TestTraceReadsInRequestedProject:
    """The detail and metrics routes read the project named by ``project_id``, as
    the list route does, even when the session's active project is another one."""

    @pytest.fixture(autouse=True)
    def project_check_uses_test_db(self, test_db, monkeypatch):
        @contextmanager
        def _fake(*_args, **_kwargs):
            yield test_db

        monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _fake)

    @pytest.fixture
    def other_project(
        self, test_db, test_organization, db_user, db_owner_user, db_status
    ) -> Project:
        project = Project(
            name="Telemetry Requested Project",
            description=fake.text(max_nb_chars=60),
            icon="📡",
            is_active=True,
            user_id=db_user.id,
            owner_id=db_owner_user.id,
            organization_id=test_organization.id,
            status_id=db_status.id,
        )
        test_db.add(project)
        test_db.flush()
        return project

    def _ingest(self, client: TestClient, test_db, project_id: str) -> str:
        span = TraceDataFactory.minimal_data(project_id=project_id)
        response = client.post(
            "/telemetry/traces", json={"spans": [span]}, headers={"X-Project-Id": project_id}
        )
        assert response.status_code == status.HTTP_200_OK
        return span["trace_id"]

    def _join(self, test_db, project: Project, test_organization, user_id) -> None:
        test_db.add(
            ProjectMembership(
                project_id=project.id, user_id=user_id, organization_id=test_organization.id
            )
        )
        test_db.flush()

    def test_trace_detail_in_another_member_project(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        db_project,
        other_project,
        authenticated_user_id,
    ):
        self._join(test_db, other_project, test_organization, authenticated_user_id)
        trace_id = self._ingest(authenticated_client, test_db, str(other_project.id))

        scope_to_project(test_db, db_project.id)
        response = authenticated_client.get(
            f"/telemetry/traces/{trace_id}?project_id={other_project.id}"
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["trace_id"] == trace_id

    def test_metrics_in_another_member_project(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        db_project,
        other_project,
        authenticated_user_id,
    ):
        self._join(test_db, other_project, test_organization, authenticated_user_id)
        self._ingest(authenticated_client, test_db, str(other_project.id))

        scope_to_project(test_db, db_project.id)
        response = authenticated_client.get(f"/telemetry/metrics?project_id={other_project.id}")

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["total_traces"] == 1

    @pytest.mark.parametrize("path", ["/telemetry/traces/{trace_id}", "/telemetry/metrics"])
    def test_a_project_the_caller_cannot_access_is_refused(
        self, path, authenticated_client: TestClient, test_db, db_project
    ):
        unknown_project = "123e4567-e89b-12d3-a456-426614174000"
        trace_id = self._ingest(authenticated_client, test_db, str(db_project.id))

        response = authenticated_client.get(
            f"{path.format(trace_id=trace_id)}?project_id={unknown_project}"
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
