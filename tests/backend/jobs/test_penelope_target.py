"""Tests for BackendEndpointTarget response metadata propagation."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from rhesis.telemetry.schemas import OTELSpan, SpanKind, StatusCode
from sqlalchemy.orm import Session

from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.services.invokers.tracing import (
    DeferredConversationLink,
    DeferredTraceData,
)
from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget


def _endpoint() -> Endpoint:
    return Endpoint(
        id=uuid4(),
        name="Support bot",
        url="https://bot.example.com/chat",
        connection_type="REST",
        description="Answers support questions",
    )


def _make_target(project_id=None):
    return BackendEndpointTarget(
        endpoint=_endpoint(),
        organization_id="org-1",
        user_id="user-1",
        project_id=project_id,
        invoke_max_attempts=1,
    )


@pytest.fixture
def target():
    return _make_target()


class TestBackendEndpointTargetResponseMetadata:
    """Verify that context, metadata, and tool_calls propagate into response_metadata."""

    def _invoke_with_response(self, target, response_data):
        """Invoke send_message with a mocked endpoint service response."""
        mock_service = AsyncMock()
        mock_service.invoke_endpoint.return_value = response_data

        with patch.object(target, "endpoint_service", mock_service):
            return target.send_message("Hello", conversation_id="conv-1")

    def test_the_conversation_keeps_its_first_messages_trace(self, target):
        """The messages share one trace; the first one's id is where their spans are."""
        self._invoke_with_response(target, {"output": "Hi.", "trace_id": "a" * 32})
        self._invoke_with_response(target, {"output": "Again.", "trace_id": "b" * 32})

        assert target.trace_id == "a" * 32

    def test_a_file_dict_with_any_id_is_recorded(self, target):
        """Penelope passes on file dicts whose id need not be a stored file's."""
        mock_service = AsyncMock()
        mock_service.invoke_endpoint.return_value = {"output": "Seen."}
        files = [{"id": "upload-1", "filename": "a.png", "content_type": "image/png"}]
        with patch.object(target, "endpoint_service", mock_service):
            result = target.send_message("Look", files=files)

        assert result.success is True
        sent = target.messages[0].files[0]
        assert (sent.id, sent.filename) == (None, "a.png")

    def test_tool_calls_propagated(self, target):
        """tool_calls from response_data appear in response_metadata."""
        tool_calls = [{"name": "search", "arguments": {"q": "test"}, "result": "ok"}]
        result = self._invoke_with_response(
            target,
            {
                "output": "Found it.",
                "conversation_id": "conv-1",
                "tool_calls": tool_calls,
            },
        )

        assert result.success is True
        assert result.metadata["tool_calls"] == tool_calls

    def test_context_propagated(self, target):
        """context from response_data appears in response_metadata."""
        context = ["doc1.pdf", "doc2.pdf"]
        result = self._invoke_with_response(
            target,
            {
                "output": "Here's the info.",
                "conversation_id": "conv-1",
                "context": context,
            },
        )

        assert result.success is True
        assert result.metadata["context"] == context

    def test_metadata_propagated(self, target):
        """metadata from response_data appears as endpoint_metadata."""
        metadata = {"model": "gpt-4", "tokens": 42}
        result = self._invoke_with_response(
            target,
            {
                "output": "Response.",
                "conversation_id": "conv-1",
                "metadata": metadata,
            },
        )

        assert result.success is True
        assert result.metadata["endpoint_metadata"] == metadata

    def test_all_fields_propagated_together(self, target):
        """context, metadata, and tool_calls all propagate simultaneously."""
        tool_calls = [{"name": "fn", "arguments": {}, "result": "r"}]
        context = ["source.pdf"]
        metadata = {"confidence": 0.95}

        result = self._invoke_with_response(
            target,
            {
                "output": "Full response.",
                "conversation_id": "conv-1",
                "context": context,
                "metadata": metadata,
                "tool_calls": tool_calls,
            },
        )

        assert result.success is True
        assert result.metadata["context"] == context
        assert result.metadata["endpoint_metadata"] == metadata
        assert result.metadata["tool_calls"] == tool_calls

    def test_missing_fields_not_in_metadata(self, target):
        """When fields are absent, they are not added to response_metadata."""
        result = self._invoke_with_response(
            target,
            {
                "output": "Plain response.",
                "conversation_id": "conv-1",
            },
        )

        assert result.success is True
        assert "context" not in result.metadata
        assert "endpoint_metadata" not in result.metadata
        assert "tool_calls" not in result.metadata

    def test_empty_tool_calls_not_propagated(self, target):
        """Empty tool_calls list is falsy and should not be propagated."""
        result = self._invoke_with_response(
            target,
            {
                "output": "Response.",
                "conversation_id": "conv-1",
                "tool_calls": [],
            },
        )

        assert result.success is True
        assert "tool_calls" not in result.metadata

    def test_none_metadata_not_propagated(self, target):
        """None metadata is not propagated."""
        result = self._invoke_with_response(
            target,
            {
                "output": "Response.",
                "conversation_id": "conv-1",
                "metadata": None,
            },
        )

        assert result.success is True
        assert "endpoint_metadata" not in result.metadata


class TestBackendEndpointTargetProjectId:
    """Verify project_id flows through BackendEndpointTarget."""

    def test_stores_project_id(self):
        assert _make_target(project_id="proj-1").project_id == "proj-1"

    def test_project_id_defaults_to_none(self):
        assert _make_target().project_id is None

    def test_endpoint_id_comes_from_the_endpoint(self):
        endpoint = _endpoint()
        target = BackendEndpointTarget(endpoint=endpoint, organization_id="org-1")
        assert target.endpoint_id == str(endpoint.id)
        assert target.target_id == str(endpoint.id)
        assert "Support bot" in target.description


class TestPinConversation:
    """Every test trace carries a conversation id, so it opens as a conversation."""

    def _target(self):
        endpoint = _endpoint()
        endpoint.project_id = uuid4()
        target = BackendEndpointTarget(endpoint=endpoint, organization_id=str(uuid4()))
        target.trace_id = "a" * 32
        return target

    def _held(self, target):
        span = OTELSpan(
            trace_id=target.trace_id,
            span_id="b" * 16,
            project_id=str(target._endpoint.project_id),
            span_name="function.endpoint_rest_invoke",
            span_kind=SpanKind.CLIENT,
            start_time=datetime.now(timezone.utc),
            end_time=datetime.now(timezone.utc),
            status_code=StatusCode.OK,
        )
        held = DeferredTraceData(
            otel_span=span,
            trace_id=target.trace_id,
            project_id=span.project_id,
            organization_id=target.organization_id,
        )
        target.deferred_traces.append(held)
        return held

    def test_spans_not_yet_written_get_the_id(self):
        target = self._target()
        held = self._held(target)
        held.reported_spans = [held.otel_span.model_copy(update={"span_id": "c" * 16})]

        target.pin_conversation()

        assert target.conversation_id
        assert held.conversation_id == target.conversation_id
        assert {span.conversation_id for span in held.spans} == {target.conversation_id}
        assert target.deferred_traces == [held]

    def test_spans_the_app_writes_get_it_through_a_link(self):
        target = self._target()

        target.pin_conversation()

        [link] = target.deferred_traces
        assert isinstance(link, DeferredConversationLink)
        assert (link.trace_id, link.conversation_id) == (target.trace_id, target.conversation_id)

    def test_the_endpoints_own_id_is_kept(self):
        target = self._target()
        target.conversation_id = "conv-1"

        target.pin_conversation()

        assert target.conversation_id == "conv-1"
        assert target.deferred_traces == []

    def test_nothing_traced_gets_nothing(self):
        target = self._target()
        target.trace_id = None

        target.pin_conversation()

        assert target.conversation_id is None


class TestToolDocumentation:
    def test_names_the_endpoint(self, target):
        doc = target.get_tool_documentation()
        assert "Support bot" in doc
        assert "https://bot.example.com/chat" in doc


class TestMakeTargetFactory:
    """make_target_factory loads the endpoint and keeps each message's failure."""

    @staticmethod
    def _make(endpoint, project_id=None):
        from rhesis.backend.jobs.endpoint.target import make_target_factory

        # get_endpoint is imported when the factory is made.
        with patch(
            "rhesis.backend.app.crud.endpoint.get_endpoint", return_value=endpoint
        ) as get_endpoint:
            factory = make_target_factory(
                org_id="org-1", user_id="user-1", db=MagicMock(spec=Session), project_id=project_id
            )
        return factory, get_endpoint

    def test_factory_passes_project_id(self):
        endpoint = _endpoint()
        factory, get_endpoint = self._make(endpoint, project_id="proj-1")

        target = factory(str(endpoint.id))

        assert get_endpoint.call_args.args[2] == "org-1"
        assert target.endpoint_id == str(endpoint.id)
        assert target.project_id == "proj-1"
        assert target.organization_id == "org-1"
        assert target.user_id == "user-1"

    def test_factory_defaults_project_id_to_none(self):
        factory, _ = self._make(_endpoint())
        assert factory(str(uuid4())).project_id is None

    def test_unknown_endpoint_raises(self):
        factory, _ = self._make(None)
        with pytest.raises(ValueError, match="not found"):
            factory(str(uuid4()))
