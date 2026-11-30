"""What an endpoint can report, from its settings."""

from typing import List

from pydantic import BaseModel

from rhesis.backend.app.constants import MappedField


class EndpointCapabilities(BaseModel):
    """Worked out from the endpoint's settings alone, so it costs no query."""

    tracing: bool
    """Calls to the endpoint create traces."""
    trace_context: bool
    """REST and WebSocket calls send a W3C ``traceparent`` header."""
    connection_type: str
    mapped: List[MappedField]
    """Response mapping fields that put something in the trace."""
    multi_turn: bool
    """The endpoint can hold a conversation."""
