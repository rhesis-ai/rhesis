"""What should have happened, which a metric compares the trace with."""

from typing import Any, Collection, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ExpectedToolCall(BaseModel):
    """A tool call a test expects: the tool's name, and optionally the arguments that matter."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    arguments: Optional[Dict[str, Any]] = None
    """Only the keys that matter. None means any arguments."""

    @classmethod
    def from_call(cls, call: Dict[str, Any], arguments: bool = True) -> "ExpectedToolCall":
        """A call from ``Trace.tool_calls`` as an expectation. Arguments recorded as anything
        but a JSON object can't be compared key by key, so they become "any arguments"."""
        found = call.get("arguments")
        kept = found if arguments and isinstance(found, dict) else None
        return cls(name=call["name"], arguments=kept)

    def without_arguments(self) -> "ExpectedToolCall":
        """The same call, expecting any arguments."""
        return self.model_copy(update={"arguments": None})


class ReplyExpectations(BaseModel):
    """What one reply of a test should be: its text and the tools it should call."""

    model_config = ConfigDict(frozen=True)

    response: Optional[str] = None
    tool_calls: Optional[List[ExpectedToolCall]] = None


class Expectations(BaseModel):
    """What a test expects. Every field is optional, and production traces have none.

    A plain string is read as the expected response, so ``expectations="Paris"`` works
    wherever ``Expectations`` does.
    """

    model_config = ConfigDict(frozen=True)

    response: Optional[str] = None
    """The expected answer, the reference a judge or exact-match check compares with."""
    goal: Optional[str] = None
    """What a conversation should achieve."""
    instructions: Optional[str] = None
    """How the test should be carried out, which judges read alongside the goal."""
    restrictions: Optional[str] = None
    """What the endpoint must not do."""
    contract: Optional[Dict[str, Any]] = None
    """The evaluation contract read from the test: the criteria the endpoint must meet."""
    tool_calls: Optional[List[ExpectedToolCall]] = None
    """The tools the endpoint should call, in order. An empty list expects no calls; None
    means the test doesn't say."""
    replies: Optional[List[ReplyExpectations]] = None
    """What each reply should be, by place: item i is the reply to the test's user message i,
    the exchange stamped ``rhesis.turn.index = i``. A reply unit is held to its own
    (``unit_expectations``)."""

    @classmethod
    def of_test(
        cls,
        replies: List[ReplyExpectations],
        scripted: bool,
        tool_calls: Optional[List[ExpectedToolCall]] = None,
        given: Collection[int] = (),
        **whole: Any,
    ) -> "Expectations":
        """A test's expectations from its replies' and its own (``whole``). ``given`` holds
        the places of history messages, not sent. Expected responses stay on their replies; a
        test without a simulation also has its last sent reply's as ``response``, for metrics
        reading only that, and its run is held to its sent replies' calls joined when every
        one lists them."""
        sent = [reply for place, reply in enumerate(replies) if place not in given]
        if tool_calls is None and scripted and sent:
            if all(reply.tool_calls is not None for reply in sent):
                tool_calls = [call for reply in sent for call in reply.tool_calls]
        said = any(r.response is not None or r.tool_calls is not None for r in replies)
        return cls(
            response=sent[-1].response if scripted and sent else None,
            tool_calls=tool_calls,
            replies=replies if said else None,
            **whole,
        )

    @model_validator(mode="before")
    @classmethod
    def _replaced_fields(cls, data: Any) -> Any:
        # Ignoring either would quietly drop every reply's expectations.
        if isinstance(data, dict):
            if "tool_calls_per_turn" in data:
                raise ValueError("tool_calls_per_turn is gone: give each reply's calls in replies")
            if "turns" in data:
                raise ValueError("turns is now replies: item i is the reply to user message i")
        return data

    def reply(self, place: Optional[int]) -> ReplyExpectations:
        """What the reply at ``place`` (0 for the first) should be; nothing when the test
        doesn't say or the place is unknown."""
        replies = self.replies or []
        if place is None or not 0 <= place < len(replies):
            return ReplyExpectations()
        return replies[place]

    @classmethod
    def coerce(
        cls, value: Union["Expectations", str, Dict[str, Any], None]
    ) -> Optional["Expectations"]:
        """``value`` as Expectations: a string is the expected response, a dict its fields."""
        if value is None or isinstance(value, Expectations):
            return value
        if isinstance(value, str):
            return cls(response=value)
        if isinstance(value, dict):
            return cls.model_validate(value)
        raise TypeError(
            f"expectations must be Expectations, a string or a dict, not {type(value).__name__}"
        )


#: What ``evaluate()`` accepts for ``expectations``: a string is the expected response.
ExpectationsLike = Union[Expectations, str, Dict[str, Any], None]
