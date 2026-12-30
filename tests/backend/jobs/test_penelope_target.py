"""Tests for BackendEndpointTarget response metadata propagation."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget


def _make_target():
    """Create a BackendEndpointTarget bypassing DB validation."""
    db = MagicMock(spec=Session)
    with (
        patch.object(BackendEndpointTarget, "validate_configuration", return_value=(True, None)),
        patch.object(BackendEndpointTarget, "_load_endpoint_metadata"),
    ):
        return BackendEndpointTarget(
            db=db,
            endpoint_id="00000000-0000-0000-0000-000000000001",
            organization_id="org-1",
            user_id="user-1",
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

    def test_the_conversation_keeps_its_first_turns_trace(self, target):
        """The turns share one trace; the first turn's id is where their spans are."""
        self._invoke_with_response(target, {"output": "Hi.", "trace_id": "a" * 32})
        self._invoke_with_response(target, {"output": "Again.", "trace_id": "b" * 32})

        assert target.conversation_trace_id == "a" * 32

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
        db = MagicMock(spec=Session)
        with (
            patch.object(
                BackendEndpointTarget, "validate_configuration", return_value=(True, None)
            ),
            patch.object(BackendEndpointTarget, "_load_endpoint_metadata"),
        ):
            target = BackendEndpointTarget(
                db=db,
                endpoint_id="00000000-0000-0000-0000-000000000001",
                organization_id="org-1",
                user_id="user-1",
                project_id="proj-1",
            )
        assert target.project_id == "proj-1"

    def test_project_id_defaults_to_none(self):
        db = MagicMock(spec=Session)
        with (
            patch.object(
                BackendEndpointTarget, "validate_configuration", return_value=(True, None)
            ),
            patch.object(BackendEndpointTarget, "_load_endpoint_metadata"),
        ):
            target = BackendEndpointTarget(
                db=db,
                endpoint_id="00000000-0000-0000-0000-000000000001",
                organization_id="org-1",
                user_id="user-1",
            )
        assert target.project_id is None


class TestMakeTargetFactory:
    """Verify make_target_factory forwards project_id."""

    def test_factory_passes_project_id(self):
        from rhesis.backend.jobs.endpoint.target import make_target_factory

        db = MagicMock(spec=Session)
        factory = make_target_factory(org_id="org-1", user_id="user-1", db=db, project_id="proj-1")

        with (
            patch.object(
                BackendEndpointTarget, "validate_configuration", return_value=(True, None)
            ),
            patch.object(BackendEndpointTarget, "_load_endpoint_metadata"),
        ):
            target = factory("00000000-0000-0000-0000-000000000001")

        assert target.project_id == "proj-1"
        assert target.organization_id == "org-1"
        assert target.user_id == "user-1"

    def test_factory_defaults_project_id_to_none(self):
        from rhesis.backend.jobs.endpoint.target import make_target_factory

        db = MagicMock(spec=Session)
        factory = make_target_factory(org_id="org-1", user_id="user-1", db=db)

        with (
            patch.object(
                BackendEndpointTarget, "validate_configuration", return_value=(True, None)
            ),
            patch.object(BackendEndpointTarget, "_load_endpoint_metadata"),
        ):
            target = factory("00000000-0000-0000-0000-000000000001")

        assert target.project_id is None


MAPS_AN_ID_BACK = {"output": "$.text", "conversation_id": "$.id"}


class TestTheFirstMessagesConversationId:
    """Without an id of its own, every simulated customer would share one conversation."""

    @pytest.fixture(params=["prefetched", "loaded"])
    def first_id(self, request):
        """The id sent with a first message, on the async and on the sync path."""

        def send(request_mapping, response_mapping):
            endpoint = MagicMock(
                request_mapping=request_mapping,
                response_mapping=response_mapping,
                description="",
            )
            service = AsyncMock()
            service.invoke_endpoint.return_value = {"output": "Hi."}
            if request.param == "prefetched":
                target = BackendEndpointTarget(endpoint=endpoint, invoke_max_attempts=1)
                target.endpoint_service = service
                response = asyncio.run(target.a_send_message("Hello"))
            else:
                with (
                    patch.object(
                        BackendEndpointTarget, "validate_configuration", return_value=(True, None)
                    ),
                    patch(
                        "rhesis.backend.jobs.execution.penelope_target.endpoint_crud.get_endpoint",
                        return_value=endpoint,
                    ),
                ):
                    target = BackendEndpointTarget(
                        db=MagicMock(spec=Session),
                        endpoint_id="00000000-0000-0000-0000-000000000001",
                    )
                target.endpoint_service = service
                response = target.send_message("Hello")
            assert response.success, response.error
            sent = service.invoke_endpoint.call_args.kwargs["input_data"].get("conversation_id")
            assert response.conversation_id == sent
            return sent

        return send

    def test_is_new_for_each_conversation_when_the_endpoint_returns_none(self, first_id):
        mapping = {"message": "{{ input }}", "thread": "{{ session_id }}"}

        first, second = first_id(mapping, {"output": "$.text"}), first_id(mapping, None)

        assert first and second and first != second

    @pytest.mark.parametrize(
        "request_mapping, response_mapping",
        [
            ({"message": "{{ input }}", "id": "{{ conversation_id }}"}, MAPS_AN_ID_BACK),
            ({"messages": "{{ messages }}"}, {"output": "$.text"}),
            (None, None),
        ],
        ids=["endpoint creates it", "we keep the history", "nothing is mapped"],
    )
    def test_is_left_out(self, first_id, request_mapping, response_mapping):
        assert first_id(request_mapping, response_mapping) is None
