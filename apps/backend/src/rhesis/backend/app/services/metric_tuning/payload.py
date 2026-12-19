"""The case payload: what a tuning case shows its metric.

A tuning case puts the metric in the system-under-test role (domain.local/adr/0003): it is a
conversation whose last reply is the answer being judged, with the turns before it as
history. It is stored as an ordinary test: each turn with its reply, as given history, and the
goal as the test's. The reference answer has no place in a test of given turns, so it stays in
``test_parameters``.

Nothing a human wrote about the case is in here. A judgement and its comment are written
after the metric has spoken and must never enter the invocation, or the scorecard measures
the metric's ability to read a hint (ADR-0005).
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from rhesis.backend.app import models
from rhesis.backend.metrics.applicability import metric_target
from rhesis.sdk.metrics import Expectations
from rhesis.sdk.metrics.targets import TargetKind
from rhesis.sdk.spec import OutputTurn, StopReason, TestOutput, TurnSource


# Where a case keeps its reference answer in ``test_parameters``.
REFERENCE_ANSWER = "reference_answer"


def judges_conversation(metric: models.Metric) -> bool:
    """Whether the metric reads a whole conversation rather than one turn of it."""
    return metric_target(metric) in (TargetKind.CONVERSATION.value, TargetKind.RUN.value)


class CaseTurn(BaseModel):
    """One turn of a case: what the system under test was asked and what it answered."""

    input: str
    reply: str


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
        """The case as a conversation that ran, every turn sent."""
        return TestOutput(
            turns=[
                OutputTurn(index=place, source=TurnSource.SCRIPT, input=t.input, reply=t.reply)
                for place, t in enumerate(self.turns)
            ],
            stop_reason=StopReason.SCRIPT_ENDED,
        )

    def expectations(self) -> Expectations:
        return Expectations(response=self.reference_answer or "", goal=self.goal or None)


def payload_of(test: models.Test) -> CasePayload:
    """A stored case's payload, read from its turns, goal and parameters."""
    turns = [t for t in test.turns or [] if isinstance(t, dict)]
    parameters = test.test_parameters if isinstance(test.test_parameters, dict) else {}
    return CasePayload(
        turns=[CaseTurn(input=t.get("input") or "", reply=t.get("reply") or "") for t in turns],
        reference_answer=parameters.get(REFERENCE_ANSWER) or None,
        goal=test.goal or None,
    )


def stored_turns(payload: CasePayload) -> List[Dict[str, Any]]:
    """A payload's turns as a test stores them."""
    return [{"input": t.input.strip(), "reply": t.reply.strip()} for t in payload.turns]


def stored_parameters(payload: CasePayload) -> Optional[Dict[str, Any]]:
    """A payload's ``test_parameters``: its reference answer, when it has one."""
    return {REFERENCE_ANSWER: payload.reference_answer} if payload.reference_answer else None
