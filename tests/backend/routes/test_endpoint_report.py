"""What an endpoint reports, through the endpoint routes."""

import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from .endpoints import APIEndpoints

ENDPOINTS = APIEndpoints.ENDPOINTS


def _create(client: TestClient, db_project, **extra) -> dict:
    response = client.post(
        ENDPOINTS.create,
        json={
            "name": f"Report Endpoint {uuid.uuid4()}",
            "connection_type": "REST",
            "url": "https://api.example.com/chat",
            "project_id": str(db_project.id),
            **extra,
        },
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


@pytest.mark.integration
class TestCapabilitiesOnResponses:
    def test_detail_and_list_carry_capabilities(self, authenticated_client, db_project):
        created = _create(
            authenticated_client,
            db_project,
            response_mapping={"output": "$.answer", "tool_calls": "$.tools"},
            endpoint_metadata={"propagate_trace_context": False},
        )
        assert created["capabilities"] == {
            "tracing": True,
            "trace_context": False,
            "connection_type": "REST",
            "mapped": ["output", "tool_calls"],
            "multi_turn": False,
        }

        detail = authenticated_client.get(ENDPOINTS.get(created["id"])).json()
        assert detail["capabilities"]["mapped"] == ["output", "tool_calls"]

        listed = authenticated_client.get(ENDPOINTS.list, params={"limit": 100}).json()
        row = next(item for item in listed if item["id"] == created["id"])
        assert row["capabilities"]["trace_context"] is False
