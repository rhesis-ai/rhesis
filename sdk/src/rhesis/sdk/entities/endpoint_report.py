"""What an endpoint can report, from its settings, and what its recent traces hold.

Mirrors the backend's ``app/constants.py`` enums and ``app/schemas/endpoint_report.py``.
The models ignore fields they don't know, so a newer backend doesn't break them.
"""

from datetime import datetime
from enum import StrEnum
from typing import List, Optional

from pydantic import BaseModel, ConfigDict


class EndpointTraceTier(StrEnum):
    """How much an endpoint's recent traces hold; the highest one present."""

    NONE = "none"
    """No trace in the window."""
    INVOCATION = "invocation"
    """Only the span Rhesis writes when it calls the endpoint."""
    REPORTED = "reported"
    """Plus spans or attributes from the response mapping."""
    TRACED = "traced"
    """Plus the endpoint's own spans."""
    UNKNOWN = "unknown"
    """The report was cut short before it could tell."""


class TargetAvailability(StrEnum):
    """Whether an endpoint can give a metric target something to judge."""

    SEEN = "seen"
    NOT_SEEN = "not_seen"
    """Possible, but nothing of the kind was seen recently."""
    NOT_POSSIBLE = "not_possible"
    """The endpoint's settings rule it out."""


class MappedField(StrEnum):
    """Response mapping fields that put something in an endpoint's trace."""

    OUTPUT = "output"
    TOOL_CALLS = "tool_calls"
    CONTEXT = "context"
    METADATA = "metadata"
    USAGE = "usage"
    CONVERSATION_ID = "conversation_id"


class _Read(BaseModel):
    model_config = ConfigDict(extra="ignore")


class EndpointCapabilities(_Read):
    """Worked out from the endpoint's settings alone."""

    tracing: bool = True
    trace_context: bool = True
    connection_type: Optional[str] = None
    mapped: List[str] = []
    """``MappedField`` values; kept as text so a field a newer backend adds still reads."""
    multi_turn: bool = False


class NameCount(_Read):
    name: str
    count: int


class KindReport(_Read):
    """The spans of one kind in the endpoint's recent traces."""

    kind: str
    target: Optional[str] = None
    spans: int = 0
    traces: int = 0
    reported_share: float = 0.0
    timed_share: float = 0.0
    token_share: Optional[float] = None
    cost_share: Optional[float] = None
    names: List[NameCount] = []


class ReportFields(_Read):
    duration: bool = False
    status: bool = False
    tokens: bool = False
    cost: bool = False


class TargetReport(_Read):
    """Whether the endpoint can give one preset target something to judge."""

    on: str
    availability: str
    """A ``TargetAvailability`` value."""
    traces: int = 0
    hint: Optional[str] = None
    """How to get spans of this kind, when they aren't seen."""


class EndpointReport(_Read):
    """What an endpoint's newest traces hold."""

    endpoint_id: str
    since: datetime
    traces: int = 0
    partial: bool = False
    tier: str = EndpointTraceTier.NONE.value
    kinds: List[KindReport] = []
    fields: ReportFields = ReportFields()
    reported_keys: List[str] = []
    targets: List[TargetReport] = []

    def target(self, on: str) -> Optional[TargetReport]:
        """The availability of the target ``on`` (``"tool_call"``…), if the report has it."""
        value = getattr(on, "value", on)
        return next((entry for entry in self.targets if entry.on == value), None)
