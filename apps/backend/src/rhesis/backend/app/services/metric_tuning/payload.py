"""The case payload: what a tuning case shows its metric.

A tuning case puts the metric in the system-under-test role (domain.local/adr/0003): it is a
conversation whose last reply is the answer being judged, with the exchanges before it as
history. It is stored as an ordinary test: each exchange as a user message and the assistant
message after it, and the goal as the test's. The reference answer has no place in written
history, so it stays in ``test_parameters``.

Nothing a human wrote about the case is in here. A judgement and its comment are written
after the metric has spoken and must never enter the invocation, or the scorecard measures
the metric's ability to read a hint (ADR-0005).
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from rhesis.backend.app import models
from rhesis.backend.app.schemas.metric_tuning import MetricTuningCaseTurn as CaseTurn
from rhesis.backend.metrics.applicability import metric_target
from rhesis.sdk.metrics import Expectations
from rhesis.sdk.metrics.targets import TargetKind
from rhesis.sdk.spec import (
    MessageRole,
    MessageSource,
    OutputMessage,
    StopReason,
    TestOutput,
)

# Where a case keeps its reference answer in ``test_parameters``.
REFERENCE_ANSWER = "reference_answer"


def judges_conversation(metric: models.Metric) -> bool:
    """Whether the metric reads a whole conversation rather than one turn of it."""
    return metric_target(metric) in (TargetKind.CONVERSATION.value, TargetKind.RUN.value)


class CasePayload(BaseModel):
    """The situation a tuning case presents to its metric."""

    turns: List[CaseTurn] = Field(default_factory=list)
    # What the system under test should have answered on the last turn. Optional: plenty of
    # metrics judge an answer without a reference to compare it to.
    reference_answer: Optional[str] = None
    # What the conversation was for, read by metrics that judge the whole conversation.
    goal: Optional[str] = None

    @property
    def earlier_turns(self) -> List[CaseTurn]:
        return self.turns[:-1]

    @property
    def judged(self) -> CaseTurn:
        return self.turns[-1] if self.turns else CaseTurn(input="", reply="")

    def output(self) -> TestOutput:
        """The case as a conversation that ran, every message sent."""
        messages = []
        for place, turn in enumerate(self.turns):
            for role, text in ((MessageRole.USER, turn.input), (MessageRole.ASSISTANT, turn.reply)):
                messages.append(
                    OutputMessage(role=role, place=place, source=MessageSource.SCRIPT, content=text)
                )
        return TestOutput(messages=messages, stop_reason=StopReason.SCRIPT_ENDED)

    def expectations(self) -> Expectations:
        return Expectations(response=self.reference_answer or "", goal=self.goal or None)


def _exchanges(messages: Any) -> List[CaseTurn]:
    """Stored messages as the case's exchanges: each user message with the reply after it."""
    turns: List[CaseTurn] = []
    for message in messages if isinstance(messages, list) else []:
        if not isinstance(message, dict):
            continue
        if message.get("role") == MessageRole.ASSISTANT and turns:
            turns[-1] = CaseTurn(input=turns[-1].input, reply=message.get("content") or "")
        elif message.get("role") == MessageRole.USER:
            turns.append(CaseTurn(input=message.get("content") or "", reply=""))
    return turns


def payload_of(test: models.Test) -> CasePayload:
    parameters = test.test_parameters if isinstance(test.test_parameters, dict) else {}
    return CasePayload(
        turns=_exchanges(test.messages),
        reference_answer=parameters.get(REFERENCE_ANSWER) or None,
        goal=test.goal or None,
    )


def stored_messages(payload: CasePayload) -> List[Dict[str, Any]]:
    """A payload's exchanges as the messages the case's test stores."""
    messages: List[Dict[str, Any]] = []
    for turn in payload.turns:
        messages.append({"role": MessageRole.USER.value, "content": turn.input})
        messages.append({"role": MessageRole.ASSISTANT.value, "content": turn.reply})
    return messages


def stored_parameters(payload: CasePayload) -> Optional[Dict[str, Any]]:
    """A payload's ``test_parameters``: its reference answer, when it has one."""
    return {REFERENCE_ANSWER: payload.reference_answer} if payload.reference_answer else None
