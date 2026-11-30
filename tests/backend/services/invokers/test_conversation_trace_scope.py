"""Multi-turn invocations find their conversation's trace per endpoint, not per project."""

from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from rhesis.backend.app.crud.telemetry import create_trace_spans
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.services.invokers.tracing import create_invocation_trace


def _endpoint(project_id) -> MagicMock:
    endpoint = MagicMock(spec=Endpoint)
    endpoint.id = uuid4()
    endpoint.name = f"endpoint-{endpoint.id}"
    endpoint.connection_type = "REST"
    endpoint.url = "https://api.example.com"
    endpoint.method = "POST"
    endpoint.project_id = project_id
    endpoint.environment = "development"
    endpoint.version_info = None
    endpoint.response_mapping = {}
    return endpoint


async def _turn(db, org_id, endpoint, conversation_id) -> str:
    """One stored invocation of a conversation's turn; returns its trace id."""
    async with create_invocation_trace(
        db,
        endpoint,
        org_id,
        conversation_id=conversation_id,
        input_data={"input": "hello"},
        deferred=True,
    ) as trace_context:
        trace_context["result"] = {"output": "hi", "conversation_id": conversation_id}
    deferred = trace_context["_deferred_trace"]
    create_trace_spans(db, deferred.spans, organization_id=org_id)
    return deferred.trace_id


@pytest.mark.integration
@pytest.mark.asyncio
async def test_two_endpoints_same_conversation_id_two_traces(test_db, test_org_id, db_project):
    endpoint_a, endpoint_b = _endpoint(db_project.id), _endpoint(db_project.id)
    conversation_id = f"shared-{uuid4().hex[:8]}"

    trace_a = await _turn(test_db, test_org_id, endpoint_a, conversation_id)
    trace_b = await _turn(test_db, test_org_id, endpoint_b, conversation_id)

    assert trace_a != trace_b


@pytest.mark.integration
@pytest.mark.asyncio
async def test_same_endpoint_same_conversation_id_one_trace(test_db, test_org_id, db_project):
    endpoint = _endpoint(db_project.id)
    conversation_id = f"own-{uuid4().hex[:8]}"

    first = await _turn(test_db, test_org_id, endpoint, conversation_id)
    second = await _turn(test_db, test_org_id, endpoint, conversation_id)

    assert first == second
