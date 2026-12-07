"""The shape of a test: written turns, what it expects, and an optional simulation.

One model for every test. A one-turn question, a scripted conversation, written history
followed by a simulated user, and a pure simulation are all a ``TestSpec``. The backend
validates tests with these models, so the rules here are the rules a saved test meets.

A test's own metrics (``TestSpec.metrics``) are ordinary metric configs with a target.
"On turn 2" is the condition ``rhesis.turn.index == 1`` in the target's ``where``.
"""

from enum import StrEnum
from typing import Annotated, Any, Dict, List, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from rhesis.sdk.metrics.base import (
    Backend,
    MetricConfig,
    MetricType,
    ScoreType,
    ThresholdOperator,
)
from rhesis.sdk.metrics.expectations import Expectations, ExpectedToolCall, TurnExpectations
from rhesis.sdk.metrics.targets import Target

MAX_TURNS = 50
"""The most turns a test can write, and the most a simulation can run."""
DEFAULT_MAX_TURNS = 10
"""A simulation's turn limit when the test doesn't set one."""
MAX_GOAL_LENGTH = 5000
MAX_SCENARIO_LENGTH = 5000
MAX_GUIDANCE_LENGTH = 10000
"""The longest ``instructions`` and ``restrictions`` can be."""


class TurnSource(StrEnum):
    """Who produced a turn, stamped on its root span as ``rhesis.turn.source``."""

    SCRIPT = "script"
    """Written in the test and sent to the endpoint."""
    GIVEN = "given"
    """Written in the test with its reply, and never sent: history the endpoint is handed."""
    SIMULATED = "simulated"
    """Written by Penelope while simulating the user."""


class Facet(StrEnum):
    """How a test runs, derived from its shape. Not stored."""

    SCRIPTED = "scripted"
    SIMULATED = "simulated"


class ExpectField(StrEnum):
    """The fields of ``Expect``, and where each may sit."""

    RESPONSE = "response"
    TOOL_CALLS = "tool_calls"
    GOAL = "goal"
    RESTRICTIONS = "restrictions"
    CONTRACT = "contract"


TEST_ONLY = frozenset({ExpectField.GOAL, ExpectField.RESTRICTIONS, ExpectField.CONTRACT})


def _stripped(value: Any) -> Any:
    """Strip text before the length checks, so blank text is no value rather than a value."""
    if not isinstance(value, str):
        return value
    return value.strip() or None


def _trimmed(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


Text = Annotated[Optional[str], BeforeValidator(_stripped)]
"""Optional text; blank becomes None."""
Name = Annotated[str, BeforeValidator(_trimmed), Field(min_length=1)]


class Expect(BaseModel):
    """Reference values the metrics compare with. On a turn: that turn's response and tool
    calls. On the test: the whole conversation's tool calls, its goal and restrictions, and
    the contract read from them."""

    model_config = ConfigDict(extra="forbid")

    response: Text = None
    """Turn only: the expected answer."""
    tool_calls: Optional[List[ExpectedToolCall]] = None
    """On a turn, that turn's calls; on the test, the conversation's, in order. An empty list
    expects no calls; None says nothing."""
    goal: Text = Field(default=None, max_length=MAX_GOAL_LENGTH)
    """Test only: what the conversation should achieve."""
    restrictions: Text = Field(default=None, max_length=MAX_GUIDANCE_LENGTH)
    """Test only: what the endpoint must not do."""
    contract: Optional[Dict[str, Any]] = None
    """Test only: the evaluation contract interpreted from the goal and restrictions."""

    def said(self) -> frozenset:
        """The fields this expectation says something about."""
        return frozenset(field for field in ExpectField if getattr(self, field) is not None)


class Simulation(BaseModel):
    """Penelope continues the conversation after the last written turn, toward the goal."""

    model_config = ConfigDict(extra="forbid")

    instructions: Text = Field(default=None, max_length=MAX_GUIDANCE_LENGTH)
    """How the simulated user behaves."""
    scenario: Text = Field(default=None, max_length=MAX_SCENARIO_LENGTH)
    """The situation and persona the simulated user plays."""
    min_turns: Optional[int] = Field(default=None, ge=1, le=MAX_TURNS)
    """Turns before Penelope may stop early. None: 80% of ``max_turns``."""
    max_turns: int = Field(default=DEFAULT_MAX_TURNS, ge=1, le=MAX_TURNS)

    @field_validator("max_turns", mode="before")
    @classmethod
    def _default_limit(cls, value: Any) -> Any:
        # Old configs store no limit as null; Penelope runs those to the default.
        return DEFAULT_MAX_TURNS if value is None else value

    @model_validator(mode="after")
    def _min_within_max(self) -> "Simulation":
        if self.min_turns is not None and self.min_turns > self.max_turns:
            raise ValueError("simulation.min_turns cannot be above simulation.max_turns")
        return self


class Turn(BaseModel):
    """One written user message. With a ``reply`` it is given history: written into the
    trace as if it happened, never sent, and never judged on its own."""

    model_config = ConfigDict(extra="forbid")

    input: Name
    """What the user says."""
    files: List[UUID] = Field(default_factory=list)
    """Files sent with this turn, by id."""
    reply: Annotated[Optional[str], BeforeValidator(_trimmed)] = None
    """The assistant's written reply. Set, even to "", the turn is given history."""
    expect: Expect = Field(default_factory=Expect)

    @property
    def is_given(self) -> bool:
        return self.reply is not None

    @property
    def source(self) -> TurnSource:
        return TurnSource.GIVEN if self.is_given else TurnSource.SCRIPT


class TestMetric(BaseModel):
    """A metric that belongs to one test. The same settings a project metric has, stored on
    the test, so it copies, exports and versions with it. Its ``id`` is written once when it
    is added and never changes: results, de-duplication and insights key on it. Its name
    can't clash with a project metric's; the backend checks that on save."""

    __test__ = False

    model_config = ConfigDict(extra="forbid", use_enum_values=True)

    id: UUID = Field(default_factory=uuid4)
    name: Name
    class_name: Name
    backend: Backend = Backend.RHESIS
    description: Optional[str] = None
    score_type: Optional[ScoreType] = None
    metric_type: Optional[MetricType] = None
    explanation: Optional[str] = None
    requires_ground_truth: Optional[bool] = None
    requires_context: Optional[bool] = None
    threshold: Optional[float] = None
    threshold_operator: Optional[ThresholdOperator] = None
    min_score: Optional[float] = None
    max_score: Optional[float] = None
    categories: Optional[List[str]] = None
    passing_categories: Optional[List[str]] = None
    reference_score: Optional[str] = None
    evaluation_prompt: Optional[str] = None
    evaluation_steps: Optional[str] = None
    reasoning: Optional[str] = None
    evaluation_examples: Optional[str] = None
    parameters: Optional[Dict[str, Any]] = None
    target: Optional[Target] = None
    """What the metric judges. None takes the metric's default target."""

    def to_metric_config(self) -> MetricConfig:
        """The config the metric factory builds a metric from."""
        return MetricConfig(**self.model_dump(mode="json", exclude_none=True))


class TestSpec(BaseModel):
    """A test. Every turn is written; a simulation continues after the last one.

    The rules (one validator, imported by the backend):

    1. A test has at least one turn, or a simulation. A simulation needs ``expect.goal``.
    2. A turn with a ``reply`` isn't sent, so it carries no expectations. It may list files:
       the history the endpoint is handed includes them.
    3. A file sits on at most one turn.
    4. ``response`` sits only on turns; ``goal``, ``restrictions`` and ``contract`` only on
       the test.
    5. A test's metrics have distinct ids and distinct names.

    Stored on every result as ``test_result.test_spec``: the test as it ran.
    """

    __test__ = False

    model_config = ConfigDict(extra="forbid")

    turns: List[Turn] = Field(default_factory=list, max_length=MAX_TURNS)
    simulation: Optional[Simulation] = None
    expect: Expect = Field(default_factory=Expect)
    metrics: List[TestMetric] = Field(default_factory=list)

    @model_validator(mode="after")
    def _rules(self) -> "TestSpec":
        problems = spec_problems(self)
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @property
    def facet(self) -> Facet:
        return Facet.SIMULATED if self.simulation is not None else Facet.SCRIPTED

    @property
    def sent_turns(self) -> List[int]:
        """Indexes of the turns sent to the endpoint."""
        return [i for i, turn in enumerate(self.turns) if not turn.is_given]

    @property
    def has_given_turns(self) -> bool:
        """Whether the endpoint must take the message history to run this test."""
        return any(turn.is_given for turn in self.turns)

    def expectations(self) -> Expectations:
        """What metrics compare the test's trace with, by place: each written turn's reply and
        tool calls, and the test's goal, restrictions, contract and tool calls. A scripted
        test's whole run is also held to its one turn's reply, and to its turns' tool calls
        joined when every turn lists them."""
        turns = [
            TurnExpectations(response=turn.expect.response, tool_calls=turn.expect.tool_calls)
            for turn in self.turns
        ]
        scripted = self.simulation is None
        tool_calls = self.expect.tool_calls
        if tool_calls is None and scripted and turns:
            if all(turn.tool_calls is not None for turn in turns):
                tool_calls = [call for turn in turns for call in turn.tool_calls]
        said = any(turn.response is not None or turn.tool_calls is not None for turn in turns)
        return Expectations(
            response=turns[0].response if scripted and len(turns) == 1 else None,
            goal=self.expect.goal,
            instructions=self.simulation.instructions if self.simulation else None,
            restrictions=self.expect.restrictions,
            contract=self.expect.contract,
            tool_calls=tool_calls,
            turns=turns if said else None,
        )


def _turn_problems(index: int, turn: Turn) -> List[str]:
    where = f"turns[{index}]"
    problems = []
    misplaced = turn.expect.said() & TEST_ONLY
    if misplaced:
        names = ", ".join(sorted(misplaced))
        problems.append(f"{where}.expect: {names} belong on the test's expect, not a turn's")
    if turn.is_given and turn.expect.said():
        problems.append(f"{where}: a turn with a reply is given history and expects nothing")
    return problems


def _file_problems(turns: List[Turn]) -> List[str]:
    seen: Dict[UUID, int] = {}
    problems = []
    for index, turn in enumerate(turns):
        for file_id in turn.files:
            if file_id in seen:
                problems.append(
                    f"turns[{index}].files: file {file_id} is already on turns[{seen[file_id]}]"
                )
            seen.setdefault(file_id, index)
    return problems


def _metric_problems(metrics: List[TestMetric]) -> List[str]:
    problems = []
    ids = [metric.id for metric in metrics]
    names = [metric.name.casefold() for metric in metrics]
    if len(set(ids)) != len(ids):
        problems.append("metrics: two metrics share an id")
    if len(set(names)) != len(names):
        problems.append("metrics: two metrics share a name")
    return problems


def spec_problems(spec: TestSpec) -> List[str]:
    """Every rule ``spec`` breaks, as messages that name the field."""
    problems = []
    if not spec.turns and spec.simulation is None:
        problems.append("turns: a test needs at least one turn, or a simulation")
    if spec.simulation is not None and not spec.expect.goal:
        problems.append("expect.goal: a simulation needs a goal")
    if spec.expect.response is not None:
        problems.append("expect.response: an expected response belongs on a turn")
    for index, turn in enumerate(spec.turns):
        problems.extend(_turn_problems(index, turn))
    problems.extend(_file_problems(spec.turns))
    problems.extend(_metric_problems(spec.metrics))
    return problems


class MetricResultKey(BaseModel):
    """What makes a stored metric result unique, within its organization and project. It
    replaces today's two keys (by test result, by trace) with one. A re-score is a new run,
    so the run is part of it; live production scoring has no run. Stored with
    ``NULLS NOT DISTINCT``, so two live rows for the same unit are one row."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_id: UUID
    """The project metric's id, or a test metric's ``TestMetric.id`` (no ``metric`` row). A
    result posted under a name no metric has keys on an id made from the name."""
    test_run_id: Optional[UUID] = None
    """None for live production scoring."""
    test_result_id: Optional[UUID] = None
    """A test result's rows: they key on it too, as some have no trace yet."""
    trace_id: Optional[str] = Field(default=None, min_length=1)
    """None until a test result's spans are linked to it."""
    subject_span_id: Optional[str] = None
    """Production only: the turn's root span a result was judged for."""
    unit_index: Optional[int] = Field(default=None, ge=0)
    """The judged unit's place in order (a turn's index for turns); None on the metric's
    combined row."""


class TestOutput(BaseModel):
    """What a result stores about its run, in ``test_result.test_output``. The conversation
    itself is in the trace."""

    __test__ = False

    model_config = ConfigDict(extra="forbid")

    trace_id: Optional[str] = None
    stop_reason: Optional[str] = None
    """Why the conversation ended: the script ran out, or Penelope's reason."""
    simulation: Optional[Dict[str, Any]] = None
    """Penelope's findings and model info, when the test simulates."""
    version_info: Optional[Dict[str, Any]] = None
