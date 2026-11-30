"""What an endpoint reports: its capabilities from settings, and what its traces hold."""

import json
import re
from typing import Any

from rhesis.backend.app.constants import MappedField
from rhesis.backend.app.models.enums import EndpointConnectionType
from rhesis.backend.app.schemas.endpoint_report import EndpointCapabilities
from rhesis.backend.app.services.invokers.conversation.tracker import CONVERSATION_FIELD_NAMES

# A request that sends the history or the conversation id holds a conversation.
_MULTI_TURN_REQUEST = re.compile(r"\{\{\s*(messages|conversation_id)\b")

#: Connections whose own spans join the trace only through the traceparent header.
_HEADER_PROPAGATED = frozenset({EndpointConnectionType.REST, EndpointConnectionType.WEBSOCKET})


def _is_mapped(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _mapped_fields(response_mapping: dict) -> list[MappedField]:
    mapped = [
        field
        for field in MappedField
        if field is not MappedField.CONVERSATION_ID and _is_mapped(response_mapping.get(field))
    ]
    if any(_is_mapped(response_mapping.get(name)) for name in CONVERSATION_FIELD_NAMES):
        mapped.append(MappedField.CONVERSATION_ID)
    return mapped


def _propagates_trace_context(endpoint: Any) -> bool:
    """``Endpoint.propagates_trace_context`` for a stored endpoint or a response schema."""
    metadata = getattr(endpoint, "endpoint_metadata", None)
    if hasattr(metadata, "model_dump"):
        metadata = metadata.model_dump()
    if isinstance(metadata, dict):
        return metadata.get("propagate_trace_context") is not False
    return True


def endpoint_capabilities(endpoint: Any) -> EndpointCapabilities:
    """What the endpoint can report, from its settings. Takes a stored endpoint or an
    endpoint response schema."""
    response_mapping = getattr(endpoint, "response_mapping", None) or {}
    if not isinstance(response_mapping, dict):
        response_mapping = {}
    mapped = _mapped_fields(response_mapping)
    request_mapping = getattr(endpoint, "request_mapping", None) or {}
    multi_turn = MappedField.CONVERSATION_ID in mapped or bool(
        _MULTI_TURN_REQUEST.search(json.dumps(request_mapping, default=str))
    )
    connection_type = getattr(endpoint, "connection_type", None)
    return EndpointCapabilities(
        tracing=not getattr(endpoint, "disable_tracing", False),
        trace_context=_propagates_trace_context(endpoint),
        connection_type=str(getattr(connection_type, "value", connection_type) or ""),
        mapped=mapped,
        multi_turn=multi_turn,
    )


def gets_traced_spans(capabilities: EndpointCapabilities) -> bool:
    """Whether the endpoint's own spans can reach its traces: tracing is on, and a REST or
    WebSocket endpoint passes trace context on."""
    if not capabilities.tracing:
        return False
    return capabilities.trace_context or capabilities.connection_type not in _HEADER_PROPAGATED
