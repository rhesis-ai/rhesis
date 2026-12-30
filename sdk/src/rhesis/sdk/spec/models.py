"""The shape of a test: the messages it writes, what it expects, and an optional simulation.

One model for every test. A test of one message, a test of several, written history
followed by a simulated user, and a pure simulation are all a ``TestSpec``. The backend
validates tests with these models, so the rules here are the rules a saved test meets.

A test's own metrics (``TestSpec.metrics``) are ordinary metric configs with a target.
"On turn 2" is the condition ``rhesis.turn.index == 1`` in the target's ``where``.
"""

from enum import StrEnum
from typing import Annotated, Any, Dict, List, Optional
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from rhesis.sdk.metrics.base import (
    Backend,
    MetricConfig,
    MetricType,
    ScoreType,
    ThresholdOperator,
)
from rhesis.sdk.metrics.expectations import Expectations, ExpectedToolCall, ReplyExpectations
from rhesis.sdk.metrics.targets import Target

MAX_MESSAGES = 50
"""The most user messages a test can write, and the most a simulation can send."""
DEFAULT_MAX_MESSAGES = 10
"""A simulation's message limit when the test doesn't set one."""
MAX_GOAL_LENGTH = 5000
MAX_SCENARIO_LENGTH = 5000
MAX_GUIDANCE_LENGTH = 10000
"""The longest ``instructions`` and ``restrictions`` can be."""


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class MessageSource(StrEnum):
    """Who wrote a user message, stamped on its exchange's root span as ``rhesis.turn.source``."""

    SCRIPT = "script"
    """Written in the test and sent to the endpoint."""
    GIVEN = "given"
    """Written in the test with its reply, and never sent: history the endpoint is handed."""
    SIMULATED = "simulated"
    """Written by Penelope while simulating the user."""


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


def _refuse(data: Any, replaced: Dict[str, str], where: str) -> Any:
    """Refuse fields from the shape before messages with a hint, rather than dropping them."""
    if isinstance(data, dict):
        found = [f"{where}{name}: {hint}" for name, hint in replaced.items() if name in data]
        if found:
            raise ValueError("; ".join(found))
    return data


class Message(BaseModel):
    """One written message. A user message is sent, unless an assistant message follows it:
    then both are history, handed to the endpoint and never sent."""

    model_config = ConfigDict(extra="forbid", use_enum_values=True)

    role: MessageRole
    content: str
    """Kept exactly as written: the spaces around it can matter, as in an encoded prompt."""
    files: List[UUID] = Field(default_factory=list)
    """Files sent with a user message, by id."""


class ReplyExpect(BaseModel):
    """What one reply should be."""

    model_config = ConfigDict(extra="forbid")

    response: Text = None
    """The expected answer."""
    tool_calls: Optional[List[ExpectedToolCall]] = None
    """The reply's calls, in order. An empty list expects no calls; None says nothing."""
    context: Optional[List[Name]] = None
    """Texts the context retrieved for the reply should contain."""

    @field_validator("context", mode="after")
    @classmethod
    def _none_expected(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        return value or None

    def says_anything(self) -> bool:
        return any(v is not None for v in (self.response, self.tool_calls, self.context))


class Expect(BaseModel):
    """Reference values the metrics compare with: the whole test's tool calls, and what each
    reply should be, by place (item i is the reply to user message i)."""

    model_config = ConfigDict(extra="forbid")

    tool_calls: Optional[List[ExpectedToolCall]] = None
    """The test's calls, in order. An empty list expects no calls; None says nothing."""
    replies: List[ReplyExpect] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _moved(cls, data: Any) -> Any:
        return _refuse(
            data,
            {
                "goal": "moved to simulation.goal",
                "restrictions": "moved to simulation.restrictions",
                "contract": "moved to simulation.contract",
                "response": "an expected response belongs on a reply, in expect.replies",
            },
            "expect.",
        )

    def reply(self, place: int) -> ReplyExpect:
        return self.replies[place] if place < len(self.replies) else ReplyExpect()


class Simulation(BaseModel):
    """Penelope continues the conversation after the last written message, toward the goal."""

    model_config = ConfigDict(extra="forbid")

    goal: Text = Field(default=None, max_length=MAX_GOAL_LENGTH)
    """What the conversation should achieve. Required."""
    restrictions: Text = Field(default=None, max_length=MAX_GUIDANCE_LENGTH)
    """What the endpoint must not do."""
    scenario: Text = Field(default=None, max_length=MAX_SCENARIO_LENGTH)
    """The situation the simulated user is in."""
    instructions: Text = Field(default=None, max_length=MAX_GUIDANCE_LENGTH)
    """How the simulated user behaves."""
    contract: Optional[Dict[str, Any]] = None
    """The evaluation contract interpreted from the goal and restrictions."""
    min_messages: Optional[int] = Field(default=None, ge=1, le=MAX_MESSAGES)
    """Messages Penelope sends before she may stop early. None: 80% of ``max_messages``."""
    max_messages: int = Field(default=DEFAULT_MAX_MESSAGES, ge=1, le=MAX_MESSAGES)

    @model_validator(mode="before")
    @classmethod
    def _moved(cls, data: Any) -> Any:
        return _refuse(
            data,
            {"min_turns": "renamed min_messages", "max_turns": "renamed max_messages"},
            "simulation.",
        )

    @field_validator("max_messages", mode="before")
    @classmethod
    def _default_limit(cls, value: Any) -> Any:
        return DEFAULT_MAX_MESSAGES if value is None else value

    @model_validator(mode="after")
    def _min_within_max(self) -> "Simulation":
        if self.min_messages is not None and self.min_messages > self.max_messages:
            raise ValueError("simulation.min_messages cannot be above simulation.max_messages")
        return self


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
    """A test: the messages it writes, and a simulation that may continue after them.

    The rules (one validator, imported by the backend):

    1. A test has at least one message, or a simulation. A simulation needs a goal.
    2. The first message is the user's; no two assistant messages follow each other. Without
       a simulation the last message is the user's, so something is sent.
    3. Files sit only on user messages, each file on one message.
    4. ``expect.replies`` has at most one item per user message, and the reply to a history
       message expects nothing.
    5. A test's metrics have distinct ids and distinct names.

    Stored on every result as ``test_result.test_spec``: the test as it ran.
    """

    __test__ = False

    model_config = ConfigDict(extra="forbid")

    messages: List[Message] = Field(default_factory=list, max_length=2 * MAX_MESSAGES)
    simulation: Optional[Simulation] = None
    expect: Expect = Field(default_factory=Expect)
    metrics: List[TestMetric] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _moved(cls, data: Any) -> Any:
        return _refuse(
            data,
            {"turns": "now messages: [{role, content, files}], expectations in expect.replies"},
            "",
        )

    @model_validator(mode="after")
    def _rules(self) -> "TestSpec":
        problems = spec_problems(self)
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @property
    def has_simulation(self) -> bool:
        return self.simulation is not None

    @property
    def user_messages(self) -> List[Message]:
        """The user messages, in order; a user message's place is its index here."""
        return [m for m in self.messages if m.role == MessageRole.USER]

    @property
    def history_places(self) -> List[int]:
        """Places of the user messages that are history: an assistant message follows them."""
        places, place = [], -1
        for message in self.messages:
            if message.role == MessageRole.USER:
                place += 1
            elif place >= 0:
                places.append(place)
        return places

    @property
    def sent_places(self) -> List[int]:
        """Places of the user messages sent to the endpoint."""
        given = set(self.history_places)
        return [p for p in range(len(self.user_messages)) if p not in given]

    @property
    def has_history(self) -> bool:
        """Whether the endpoint must take the message history to run this test."""
        return any(m.role == MessageRole.ASSISTANT for m in self.messages)

    def written_reply(self, place: int) -> Optional[str]:
        """The assistant message written after user message ``place``, if it is history."""
        seen = -1
        for index, message in enumerate(self.messages):
            if message.role == MessageRole.USER:
                seen += 1
                if seen == place:
                    after = self.messages[index + 1] if index + 1 < len(self.messages) else None
                    if after is not None and after.role == MessageRole.ASSISTANT:
                        return after.content
                    return None
        return None

    def expectations(self) -> Expectations:
        """What metrics compare the test's trace with, by place."""
        count = len(self.user_messages)
        replies = [self.expect.reply(place) for place in range(count)]
        simulation = self.simulation or Simulation()
        return Expectations.of_test(
            [
                ReplyExpectations(response=r.response, tool_calls=r.tool_calls, context=r.context)
                for r in replies
            ],
            scripted=self.simulation is None,
            tool_calls=self.expect.tool_calls,
            given=set(self.history_places),
            goal=simulation.goal,
            instructions=simulation.instructions,
            restrictions=simulation.restrictions,
            contract=simulation.contract,
        )


def _order_problems(spec: TestSpec) -> List[str]:
    messages = spec.messages
    problems = []
    if messages and messages[0].role != MessageRole.USER:
        problems.append("messages[0]: the first message is the user's")
    for index in range(1, len(messages)):
        if messages[index].role == messages[index - 1].role == MessageRole.ASSISTANT:
            problems.append(f"messages[{index}]: two assistant messages in a row")
    if spec.simulation is None and messages and messages[-1].role != MessageRole.USER:
        problems.append(
            "messages: without a simulation the last message is the user's, so something is sent"
        )
    if len(spec.user_messages) > MAX_MESSAGES:
        problems.append(f"messages: at most {MAX_MESSAGES} user messages")
    return problems


def _message_problems(messages: List[Message]) -> List[str]:
    seen: Dict[UUID, int] = {}
    problems = []
    for index, message in enumerate(messages):
        where = f"messages[{index}]"
        if message.role == MessageRole.USER and not message.content.strip():
            problems.append(f"{where}.content: a user message says something")
        if message.role == MessageRole.ASSISTANT and message.files:
            problems.append(f"{where}.files: files go on user messages")
        for file_id in message.files:
            if file_id in seen:
                problems.append(
                    f"{where}.files: file {file_id} is already on messages[{seen[file_id]}]"
                )
            seen.setdefault(file_id, index)
    return problems


def _reply_problems(spec: TestSpec) -> List[str]:
    count = len(spec.user_messages)
    problems = []
    if len(spec.expect.replies) > count:
        problems.append(
            f"expect.replies: {len(spec.expect.replies)} items for {count} user messages"
        )
    for place in spec.history_places:
        if spec.expect.reply(place).says_anything():
            problems.append(
                f"expect.replies[{place}]: user message {place} is history, its reply is written"
            )
    return problems


def _metric_problems(metrics: List[TestMetric]) -> List[str]:
    problems = []
    ids = [metric.id for metric in metrics]
    names = [metric.name.casefold() for metric in metrics]
    if len(set(ids)) != len(ids):
        problems.append("metrics: two metrics share an id")
    if len(set(names)) != len(names):
        problems.append("metrics: two metrics share a name")
    for metric in metrics:
        problems.extend(f"metrics.{metric.name}: {p}" for p in _question_problems(metric))
    return problems


def _question_problems(metric: TestMetric) -> List[str]:
    from rhesis.sdk.metrics.mentions import judge_problems
    from rhesis.sdk.metrics.metric_input import MENTIONING_TEXT
    from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory

    factory = RhesisMetricFactory()
    if metric.class_name not in factory.list_supported_metrics():
        return []
    texts = [getattr(metric, key) for key in MENTIONING_TEXT]
    on = metric.target.on.value if metric.target else None
    return judge_problems(factory.metric_class(metric.class_name), texts, on)


def spec_problems(spec: TestSpec) -> List[str]:
    """Every rule ``spec`` breaks, as messages that name the field."""
    problems = []
    if not spec.messages and spec.simulation is None:
        problems.append("messages: a test needs at least one message, or a simulation")
    if spec.simulation is not None and not spec.simulation.goal:
        problems.append("simulation.goal: a simulation needs a goal")
    problems.extend(_order_problems(spec))
    problems.extend(_message_problems(spec.messages))
    problems.extend(_reply_problems(spec))
    problems.extend(_metric_problems(spec.metrics))
    return problems
