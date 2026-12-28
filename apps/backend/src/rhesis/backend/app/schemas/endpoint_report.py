"""What an endpoint can report, from its settings, and what its recent traces hold."""

from datetime import datetime
from typing import List, Optional
from uuid import UUID

from pydantic import BaseModel, PrivateAttr

from rhesis.backend.app.constants import EndpointTraceTier, MappedField, TargetAvailability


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
    """The endpoint carries a conversation past its first turn. Shown, never a gate: every
    endpoint holds a conversation, if only of one turn."""
    takes_history: bool
    """The request mapping sends ``{{ messages }}``, so written history reaches the endpoint."""


class NameCount(BaseModel):
    name: str
    count: int


class KindReport(BaseModel):
    """The spans of one kind in the endpoint's recent traces."""

    kind: str
    target: Optional[str] = None
    """The preset target that judges spans of this kind one by one, if any."""
    spans: int
    traces: int
    reported_share: float
    """Share of the spans built from what a response reported, which have no timing."""
    timed_share: float
    """Share of the spans the endpoint recorded, with their own timing."""
    token_share: Optional[float] = None
    """Model calls only: share reporting token counts."""
    cost_share: Optional[float] = None
    """Model calls only: share with a price."""
    names: List[NameCount] = []
    """The most frequent tool, agent, model or span names, at most 20."""
    # Every name seen, and what the endpoint recorded rather than reported, for availability.
    _all_names: set = PrivateAttr(default_factory=set)
    _recorded_names: set = PrivateAttr(default_factory=set)
    _recorded_traces: int = PrivateAttr(default=0)


class ReportFields(BaseModel):
    """Whether any span in the window has each field."""

    duration: bool = False
    status: bool = False
    tokens: bool = False
    cost: bool = False


class TargetReport(BaseModel):
    """Whether the endpoint can give one preset target something to judge."""

    on: str
    availability: TargetAvailability
    traces: int = 0
    """Traces holding spans the target judges; every trace for a whole-trace target."""
    hint: Optional[str] = None
    """How to get spans of this kind, when they aren't seen."""


class EndpointReport(BaseModel):
    """What an endpoint's newest traces hold, computed on each request."""

    endpoint_id: UUID
    since: datetime
    traces: int = 0
    partial: bool = False
    """The time limit cut the report short; what it has is still right."""
    tier: EndpointTraceTier = EndpointTraceTier.NONE
    kinds: List[KindReport] = []
    fields: ReportFields = ReportFields()
    reported_keys: List[str] = []
    """``rhesis.reported.*`` attribute keys on invocation spans, at most 50."""
    targets: List[TargetReport] = []
    """Every preset target's availability; empty on a core install, which runs no metric."""


class EndpointTargetAvailability(BaseModel):
    """Whether one of a project's endpoints gives a target something to judge."""

    endpoint_id: UUID
    name: str
    availability: TargetAvailability
    traces: int = 0
    """Its recent traces holding spans the target picks; every trace for a whole-trace
    target."""
    recent_traces: Optional[int] = 0
    """Its recent traces read; None when reading them ran out of time (``partial``)."""
    hint: Optional[str] = None
    """How to get what the target picks, when it isn't seen or can't be."""


class TargetAvailabilityReport(BaseModel):
    """Which of a project's endpoints give a target something to judge."""

    since: datetime
    endpoints: List[EndpointTargetAvailability] = []
    """At most ``MAX_AVAILABILITY_ENDPOINTS``, by name."""
    more_endpoints: bool = False
    """The project has more endpoints than ``endpoints`` lists."""
    partial: bool = False
    """Reading the traces ran out of time. Availability then comes from settings alone: an
    endpoint whose settings allow the target reads ``not_seen`` with ``recent_traces`` null."""
