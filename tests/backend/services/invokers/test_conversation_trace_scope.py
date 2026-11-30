"""Multi-turn invocations find their conversation's trace per endpoint, not per project."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from rhesis.telemetry.schemas import SpanKind, StatusCode

from rhesis.backend.app.constants import ENDPOINT_ID_SPAN_ATTRIBUTE
from rhesis.backend.app.crud.telemetry import create_trace_spans, get_trace_id_for_conversation
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.endpoint import off_loop
from rhesis.backend.app.services.endpoint.service import EndpointService
from rhesis.backend.app.services.invokers.tracing import create_invocation_trace
from rhesis.backend.app.services.telemetry import conversation_linking


def _endpoint(project_id, organization_id=None) -> MagicMock:
    endpoint = MagicMock(spec=Endpoint)
    endpoint.id = uuid4()
    endpoint.name = f"endpoint-{endpoint.id}"
    endpoint.connection_type = "REST"
    endpoint.url = "https://api.example.com"
    endpoint.method = "POST"
    endpoint.project_id = project_id
    endpoint.organization_id = organization_id
    endpoint.environment = "development"
    endpoint.version_info = None
    endpoint.request_mapping = {"query": "{{ input }}", "conversation_id": "{{ conversation_id }}"}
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


def _sdk_span(trace_id, project_id, *, parent=None, **attributes) -> OTELSpanCreate:
    now = datetime.now(timezone.utc)
    return OTELSpanCreate(
        trace_id=trace_id,
        span_id=uuid4().hex[:16],
        parent_span_id=parent,
        project_id=str(project_id),
        environment="development",
        span_name="function.chat" if parent is None else "ai.llm.invoke",
        span_kind=SpanKind.INTERNAL,
        start_time=now,
        end_time=now + timedelta(seconds=1),
        status_code=StatusCode.OK,
        attributes=attributes,
    )


def _store(db, org_id, spans):
    stored = create_trace_spans(db, spans, organization_id=org_id)
    return conversation_linking.apply_pending_conversation_links(db, stored)


@pytest.mark.integration
def test_turn_two_finds_turn_one_before_its_root_is_stored(
    test_db, test_org_id, db_project, monkeypatch
):
    # An SDK endpoint's first turn: its child spans are stored, while its root (which
    # names the endpoint and ends last) is still in the SDK's next export batch.
    cache = conversation_linking.ConversationLinkingCache()
    monkeypatch.setattr(conversation_linking, "_cache", cache)
    endpoint = _endpoint(db_project.id, test_org_id)
    project = str(db_project.id)
    conversation_id = f"sdk-{uuid4().hex[:8]}"
    trace_id = uuid4().hex
    root = _sdk_span(trace_id, project, **{ENDPOINT_ID_SPAN_ATTRIBUTE: str(endpoint.id)})
    _store(test_db, test_org_id, [_sdk_span(trace_id, project, parent=root.span_id)])

    EndpointService._link_first_turn_trace(
        test_db, trace_id, conversation_id, test_org_id, project, str(endpoint.id)
    )
    turn_two = {"conversation_id": conversation_id}

    assert off_loop._existing_trace_id(test_db, endpoint, turn_two, test_org_id) == trace_id
    # Another child batch of the trace leaves the link parked.
    assert _store(test_db, test_org_id, [_sdk_span(trace_id, project, parent=root.span_id)]) == 0
    assert off_loop._existing_trace_id(test_db, endpoint, turn_two, test_org_id) == trace_id

    # The root arrives: the link is applied, and the database answers from then on.
    # The root and the later child batch, both stored without the conversation id.
    assert _store(test_db, test_org_id, [root]) == 2
    found = get_trace_id_for_conversation(
        test_db, conversation_id, project, test_org_id, endpoint_id=endpoint.id
    )
    assert found == trace_id
    assert (
        cache.get_trace_id_for_conversation(test_org_id, project, conversation_id, str(endpoint.id))
        is None
    )
