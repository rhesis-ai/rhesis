"""What a test result stores about its run, in ``test_result.test_output``.

Every result has the same shape: the messages of the run, in order, each user message
followed by its reply, then why the conversation stopped and, when the result is an Error,
why. Verdicts are not here: they are metric results, and a reviewer's verdict on a reply is
their annotation.
"""

from enum import StrEnum
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rhesis.sdk.spec.models import MessageRole, MessageSource


class StopReason(StrEnum):
    """Why a conversation ended."""

    SCRIPT_ENDED = "script_ended"
    """Every written message ran and nothing simulated after them."""
    GOAL_ACHIEVED = "goal_achieved"
    """Penelope stopped because she judged the goal met."""
    GOAL_FAILED = "goal_failed"
    """Penelope stopped because a criterion was broken."""
    MAX_MESSAGES = "max_messages"
    """Penelope sent as many messages as the simulation allows."""
    TIMEOUT = "timeout"
    """Penelope's own time limit; the conversation is still judged."""
    ERROR = "error"
    """See ``TestOutput.error``."""


class ErrorKind(StrEnum):
    """Why a result is an Error and was not judged."""

    NOT_RUN = "not_run"
    """Refused before any message was sent: a broken rule, no model, an unusable contract."""
    ENDPOINT = "endpoint"
    """A written message, or the first simulated one, got no reply."""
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


class OutputMessage(BaseModel):
    """One message of the run. A user message and its reply share a ``place``."""

    model_config = ConfigDict(extra="forbid", use_enum_values=True)

    role: MessageRole
    place: int = Field(ge=0)
    """The exchange it belongs to, as stamped on its root span (``rhesis.turn.index``)."""
    source: MessageSource
    """Who wrote the exchange's user message; its reply carries the same."""
    content: Optional[str] = None
    """The full text; span attributes cut long texts. None on a reply that failed."""
    files: List[SentFile] = Field(default_factory=list)
    """User messages only."""
    span_id: Optional[str] = None
    """The exchange's root span, when the backend wrote it."""
    context: Optional[List[Any]] = None
    metadata: Optional[Dict[str, Any]] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None
    fields: Optional[Dict[str, Any]] = None
    """The response mapping's other fields, as the endpoint returned them."""
    reasoning: Optional[str] = None
    """Penelope's reasoning, on the user messages she wrote."""
    error: Optional[EndpointFailure] = None
    """On a reply that failed."""

    @property
    def is_user(self) -> bool:
        return self.role == MessageRole.USER

    @property
    def sent(self) -> bool:
        return self.source != MessageSource.GIVEN


class RunError(BaseModel):
    """Why a result is an Error."""

    model_config = ConfigDict(extra="forbid")

    kind: ErrorKind
    message: str
    """For the user."""
    place: Optional[int] = None
    """The exchange that failed; its reply's ``error`` holds the details."""
    failure: Optional[EndpointFailure] = None
    """An endpoint failure with no reply recorded for it."""


class SimulationSummary(BaseModel):
    """What Penelope reports about the messages she wrote, besides the messages themselves."""

    model_config = ConfigDict(extra="forbid")

    findings: List[str] = Field(default_factory=list)
    model: Optional[Dict[str, Any]] = None
    """The model that played the user."""


class TestOutput(BaseModel):
    """What a result stores about its run. Stored with ``exclude_none``."""

    __test__ = False

    model_config = ConfigDict(extra="forbid")

    messages: List[OutputMessage] = Field(default_factory=list)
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
        users = [m.place for m in self.messages if m.is_user]
        if users != list(range(len(users))):
            raise ValueError("messages: user message places must run 0, 1, 2, ... in order")
        if not all(self._follows_its_user(i) for i in range(len(self.messages))):
            raise ValueError("messages: a reply follows the user message with its place")
        if self.stop_reason == StopReason.ERROR and self.error is None:
            raise ValueError("error: a run that stopped on an error says why")
        place = self.error.place if self.error else None
        if place is not None and not (0 <= place < len(users)):
            raise ValueError("error.place: names no message")
        if any(
            m.reasoning and (not m.is_user or m.source != MessageSource.SIMULATED)
            for m in self.messages
        ):
            raise ValueError("messages: only a simulated user message has reasoning")
        if any(m.error and m.is_user for m in self.messages):
            raise ValueError("messages: only a reply has an error")
        if self.simulation is not None and self.stop_reason == StopReason.SCRIPT_ENDED:
            raise ValueError("simulation: a run whose script ended simulated nothing")
        return self

    def _follows_its_user(self, index: int) -> bool:
        message = self.messages[index]
        if message.is_user:
            return True
        before = self.messages[index - 1] if index else None
        return before is not None and before.is_user and before.place == message.place

    @property
    def scoreable(self) -> bool:
        """Whether its metrics may be judged: anything with an error is an Error."""
        return self.error is None

    @property
    def user_messages(self) -> List[OutputMessage]:
        return [m for m in self.messages if m.is_user]

    def reply_to(self, place: int) -> Optional[OutputMessage]:
        """The reply to the user message at ``place``, if one was recorded."""
        return next((m for m in self.messages if not m.is_user and m.place == place), None)

    @property
    def sent_replies(self) -> List[OutputMessage]:
        """The replies the endpoint sent, written history left out."""
        return [m for m in self.messages if not m.is_user and m.sent]

    @property
    def last_reply(self) -> Optional[str]:
        """The endpoint's last reply."""
        replies = [m.content for m in self.sent_replies if m.content]
        return replies[-1] if replies else None

    def endpoint_failure(self) -> Optional[EndpointFailure]:
        """The endpoint failure that made this an Error, if one did."""
        if self.error is None or self.error.kind != ErrorKind.ENDPOINT:
            return None
        if self.error.place is not None:
            reply = self.reply_to(self.error.place)
            return (reply.error if reply else None) or self.error.failure
        return self.error.failure

    def transcript(self) -> str:
        """Every message as text, for search and exports; written history is marked."""
        lines = []
        for message in self.messages:
            if message.content is None or (not message.is_user and not message.content):
                continue
            who = "User" if message.is_user else "Assistant"
            given = "" if message.sent else " (history)"
            lines.append(f"{who}{given}: {message.content}")
        return "\n".join(lines)

    def dumped(self) -> Dict[str, Any]:
        """The JSON ``test_result.test_output`` holds."""
        return self.model_dump(mode="json", exclude_none=True)
