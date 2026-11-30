"""What an endpoint can report, from its settings alone."""

from types import SimpleNamespace

import pytest

from rhesis.backend.app.constants import MappedField
from rhesis.backend.app.services.endpoint_report import endpoint_capabilities, gets_traced_spans


def _endpoint(**fields):
    defaults = {
        "connection_type": "REST",
        "disable_tracing": False,
        "endpoint_metadata": None,
        "response_mapping": None,
        "request_mapping": None,
    }
    return SimpleNamespace(**{**defaults, **fields})


@pytest.mark.unit
class TestEndpointCapabilities:
    def test_rest_with_mappings(self):
        caps = endpoint_capabilities(
            _endpoint(
                response_mapping={
                    "output": "$.answer",
                    "tool_calls": "$.tools",
                    "metadata": "$.meta",
                    "session_id": "$.session",
                    "context": "  ",
                }
            )
        )
        assert caps.mapped == [
            MappedField.OUTPUT,
            MappedField.TOOL_CALLS,
            MappedField.METADATA,
            MappedField.CONVERSATION_ID,
        ]
        assert caps.multi_turn is True
        assert caps.tracing is True
        assert caps.trace_context is True
        assert gets_traced_spans(caps) is True

    def test_rest_without_mappings(self):
        caps = endpoint_capabilities(_endpoint())
        assert caps.mapped == []
        assert caps.multi_turn is False
        assert caps.connection_type == "REST"

    def test_history_in_the_request_holds_a_conversation(self):
        caps = endpoint_capabilities(_endpoint(request_mapping={"messages": "{{ messages }}"}))
        assert caps.multi_turn is True

    def test_sdk_gets_traced_spans_without_trace_context(self):
        caps = endpoint_capabilities(
            _endpoint(connection_type="SDK", endpoint_metadata={"propagate_trace_context": False})
        )
        assert caps.trace_context is False
        assert gets_traced_spans(caps) is True

    def test_websocket_with_trace_context_off_gets_no_traced_spans(self):
        caps = endpoint_capabilities(
            _endpoint(
                connection_type="WebSocket", endpoint_metadata={"propagate_trace_context": False}
            )
        )
        assert caps.trace_context is False
        assert gets_traced_spans(caps) is False

    def test_rest_with_trace_context_off_gets_no_traced_spans(self):
        endpoint = _endpoint(endpoint_metadata={"propagate_trace_context": False})
        caps = endpoint_capabilities(endpoint)
        assert gets_traced_spans(caps) is False

    def test_tracing_off(self):
        caps = endpoint_capabilities(_endpoint(connection_type="SDK", disable_tracing=True))
        assert caps.tracing is False
        assert gets_traced_spans(caps) is False

    def test_reads_a_response_schema_too(self):
        from rhesis.backend.app.schemas.endpoint import EndpointMetadata

        endpoint = _endpoint(endpoint_metadata=EndpointMetadata(propagate_trace_context=False))
        assert endpoint_capabilities(endpoint).trace_context is False
