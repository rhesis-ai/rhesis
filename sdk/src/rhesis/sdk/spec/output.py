"""What a test result stores about its run, in ``test_result.test_output``.

Every result has the same shape: the turns that ran, in order, each with who wrote it, what
went in and what came back, then why the conversation stopped and, when the result is an
Error, why. Verdicts are not here: they are metric results, and a reviewer's verdict on a
turn is their annotation.
"""

from enum import StrEnum
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rhesis.sdk.spec.models import TurnSource


class StopReason(StrEnum):
    """Why a conversation ended."""

    SCRIPT_ENDED = "script_ended"
    """Every written turn ran and nothing simulated after them."""
    GOAL_ACHIEVED = "goal_achieved"
    """Penelope stopped because she judged the goal met."""
    GOAL_FAILED = "goal_failed"
    """Penelope stopped because a criterion was broken."""
    MAX_TURNS = "max_turns"
    TIMEOUT = "timeout"
    """Penelope's own time limit; the conversation is still judged."""
    ERROR = "error"
    """See ``TestOutput.error``."""


class ErrorKind(StrEnum):
    """Why a result is an Error and was not judged."""

    NOT_RUN = "not_run"
    """Refused before any turn was sent: a broken rule, no model, an unusable contract."""
    ENDPOINT = "endpoint"
    """A written turn, or the first simulated one, failed."""
    SIMULATION = "simulation"
    """Penelope stopped the conversation early."""
    RUN = "run"
    """The run failed around the conversation: a time limit, a crash."""
    JUDGING = "judging"
    """A re-score couldn't judge the stored conversation."""


class EndpointFailure(BaseModel):
    """A call to the endpoint that failed, as the invoker reported it."""

    model_config = ConfigDict(extra="forbid")

    message: str
    """The target's own words when it gave any, else the invoker's."""
    error_type: Optional[str] = None
    """``http_error``, ``network_error``, ``sdk_timeout`` and the like."""
    status_code: Optional[int] = None
    reason: Optional[str] = None
    response_content: Optional[str] = None
    """The target's response body, usually where the real reason is."""
    details: Optional[Dict[str, Any]] = None
    """The rest: the request, response headers, URI, duration."""


class SentFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Optional[UUID] = None
    """None on files recorded before results kept their ids."""
    filename: str
    content_type: Optional[str] = None


class OutputTurn(BaseModel):
    """One turn as it ran."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    """Its place in the conversation, as stamped on its root span (``rhesis.turn.index``)."""
    source: TurnSource
    input: str
    """The full text sent, or given; span attributes cut long texts."""
    reply: Optional[str] = None
    """None when the call failed."""
    files: List[SentFile] = Field(default_factory=list)
    span_id: Optional[str] = None
    """The turn's root span, when the backend wrote it."""
    context: Optional[List[Any]] = None
    metadata: Optional[Dict[str, Any]] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None
    fields: Optional[Dict[str, Any]] = None
    """The response mapping's other fields, as the endpoint returned them."""
    reasoning: Optional[str] = None
    """Penelope's reasoning, on the turns she wrote."""
    error: Optional[EndpointFailure] = None

    @property
    def sent(self) -> bool:
        return self.source != TurnSource.GIVEN


class RunError(BaseModel):
    """Why a result is an Error."""

    model_config = ConfigDict(extra="forbid")

    kind: ErrorKind
    message: str
    """For the user."""
    turn_index: Optional[int] = None
    """The turn that failed; its ``error`` holds the details."""
    failure: Optional[EndpointFailure] = None
    """An endpoint failure with no turn recorded for it."""


class SimulationSummary(BaseModel):
    """What Penelope reports about the turns she wrote, besides the turns themselves."""

    model_config = ConfigDict(extra="forbid")

    findings: List[str] = Field(default_factory=list)
    model: Optional[Dict[str, Any]] = None
    """The model that played the user."""


class TestOutput(BaseModel):
    """What a result stores about its run. Stored with ``exclude_none``."""

    __test__ = False

    model_config = ConfigDict(extra="forbid")

    turns: List[OutputTurn] = Field(default_factory=list)
    stop_reason: StopReason
    error: Optional[RunError] = None
    """Set when the result is an Error; nothing is judged then."""
    trace_id: Optional[str] = None
    trace_project_id: Optional[str] = None
    """Only on results judged from a trace stored in another project."""
    conversation_id: Optional[str] = None
    simulation: Optional[SimulationSummary] = None
    version_info: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def _consistent(self) -> "TestOutput":
        if [turn.index for turn in self.turns] != list(range(len(self.turns))):
            raise ValueError("turns: indexes must run 0, 1, 2, ... in order")
        if self.stop_reason == StopReason.ERROR and self.error is None:
            raise ValueError("error: a run that stopped on an error says why")
        index = self.error.turn_index if self.error else None
        if index is not None and not (0 <= index < len(self.turns)):
            raise ValueError("error.turn_index: names no turn")
        if any(t.reasoning and t.source != TurnSource.SIMULATED for t in self.turns):
            raise ValueError("turns: only a simulated turn has reasoning")
        if self.simulation is not None and self.stop_reason == StopReason.SCRIPT_ENDED:
            raise ValueError("simulation: a run whose script ended simulated nothing")
        return self

    @property
    def scoreable(self) -> bool:
        """Whether its metrics may be judged: anything with an error is an Error."""
        return self.error is None

    @property
    def sent_turns(self) -> List[OutputTurn]:
        return [turn for turn in self.turns if turn.sent]

    @property
    def last_reply(self) -> Optional[str]:
        """The last sent turn's reply."""
        replies = [turn.reply for turn in self.sent_turns if turn.reply]
        return replies[-1] if replies else None

    @property
    def single_reply(self) -> bool:
        """One turn, sent, and nothing simulated: read as one question and its answer."""
        return (
            len(self.turns) == 1
            and self.turns[0].source == TurnSource.SCRIPT
            and self.simulation is None
        )

    @property
    def is_conversation(self) -> bool:
        """Turns to read as a conversation, not one question and its answer."""
        return bool(self.turns) and not self.single_reply

    def endpoint_failure(self) -> Optional[EndpointFailure]:
        """The endpoint failure that made this an Error, if one did."""
        if self.error is None or self.error.kind != ErrorKind.ENDPOINT:
            return None
        if self.error.turn_index is not None:
            return self.turns[self.error.turn_index].error or self.error.failure
        return self.error.failure

    def transcript(self) -> str:
        """Every turn as text, for search and exports; given history is marked."""
        lines = []
        for turn in self.turns:
            given = "" if turn.sent else " (given)"
            lines.append(f"User{given}: {turn.input}")
            if turn.reply:
                lines.append(f"Assistant{given}: {turn.reply}")
        return "\n".join(lines)

    def text(self) -> str:
        """The one reply, or the whole conversation as text."""
        return (self.last_reply or "") if self.single_reply else self.transcript()

    def dumped(self) -> Dict[str, Any]:
        """The JSON ``test_result.test_output`` holds."""
        return self.model_dump(mode="json", exclude_none=True)
