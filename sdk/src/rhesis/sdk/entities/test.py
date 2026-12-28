from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, Dict, Iterable, List, Optional, Union

from pydantic import BaseModel, Field, field_validator, model_validator

if TYPE_CHECKING:
    from rhesis.sdk.entities.annotation import Annotation, Verdict
    from rhesis.sdk.entities.file import File

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors
from rhesis.sdk.entities.endpoint import Endpoint
from rhesis.sdk.entities.test_result import TestResult
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.enums import TestOrigin
from rhesis.sdk.metrics.expectations import ExpectedToolCall
from rhesis.sdk.spec import (
    Expect,
    Message,
    MessageRole,
    ReplyExpect,
    Simulation,
    TestMetric,
    TestOutput,
    TestSpec,
)
from rhesis.sdk.spec.released import prompt_alone, upgrade_fields

ENDPOINT = Endpoints.TESTS

#: The fields that describe the test itself, as ``rhesis.sdk.spec.TestSpec`` has them.
SPEC_FIELDS = ("messages", "simulation", "expect", "metrics")
#: Shorthands for a test of one message.
MESSAGE_SHORTHANDS = ("input", "expected_response")
#: Shorthands for a simulation; any of them, or ``simulate=True``, makes the test simulate.
SIMULATION_SHORTHANDS = (
    "goal",
    "restrictions",
    "instructions",
    "scenario",
    "min_messages",
    "max_messages",
)


def _kept(calls: List[ExpectedToolCall], arguments: bool) -> List[ExpectedToolCall]:
    return calls if arguments else [call.without_arguments() for call in calls]


def _given(data: Dict[str, Any], names: tuple) -> Dict[str, Any]:
    """The shorthands among ``names`` that ``data`` sets, removed from it."""
    values = {name: data.pop(name) for name in names if name in data}
    return {name: value for name, value in values.items() if value is not None}


def _refuse_both(data: Dict[str, Any], field: str, names: Iterable[str]) -> None:
    if data.get(field) is not None:
        raise ValueError(f"Pass {', '.join(sorted(names))} or {field}, not both")


def _expand_message(data: Dict[str, Any], message: Dict[str, Any]) -> None:
    _refuse_both(data, "messages", message)
    if "input" not in message:
        raise ValueError("expected_response needs an input")
    data["messages"] = [{"role": MessageRole.USER.value, "content": message["input"]}]
    if message.get("expected_response") is not None:
        current = data.get("expect") or {}
        if isinstance(current, Expect):
            current = current.model_dump(exclude_none=True)
        if current.get("replies"):
            raise ValueError("Pass expected_response or expect.replies, not both")
        data["expect"] = {**current, "replies": [{"response": message["expected_response"]}]}


def _expanded(data: Dict[str, Any]) -> Dict[str, Any]:
    """``data`` with its shorthands written out as messages, expect and simulation."""
    if "turns" in data:
        raise ValueError(
            "turns is now messages=[{role, content, files}], with expectations in expect.replies"
        )
    data = upgrade_fields(data)
    shorthands = sorted({*MESSAGE_SHORTHANDS, *SIMULATION_SHORTHANDS} & data.keys())
    if data.get("id") is not None and shorthands:
        # A shorthand replaces the part it fills, so on a stored test it would drop the rest.
        raise ValueError(
            f"{', '.join(shorthands)} describe a new test. Pull a stored one and change its "
            "messages, expect or simulation instead"
        )
    message = _given(data, MESSAGE_SHORTHANDS)
    simulation = _given(data, SIMULATION_SHORTHANDS)
    simulate = data.pop("simulate", None)
    if message:
        _expand_message(data, message)
    if simulate is False and simulation:
        raise ValueError(f"{', '.join(sorted(simulation))} only apply to a test that simulates")
    if simulate or simulation:
        _refuse_both(data, "simulation", [*simulation, "simulate"])
        data["simulation"] = simulation
    return data


class TestConfiguration(BaseModel):
    """What a Multi-Turn test held in rhesis-sdk 0.24.0, kept so its scripts still run. New code
    writes ``Test(goal=..., max_messages=...)``."""

    __test__ = False

    goal: Optional[str] = None
    instructions: Optional[str] = None
    restrictions: Optional[str] = None
    scenario: Optional[str] = None
    max_turns: Optional[int] = None
    min_turns: Optional[int] = None
    expected_tool_calls: Optional[List[ExpectedToolCall]] = None
    expected_tool_calls_per_turn: Optional[List[Optional[List[ExpectedToolCall]]]] = None


class Test(BaseEntity):
    """A test: the messages it writes, what it expects, an optional simulation and its own
    metrics, with the labels it is filed under.

    The shape is ``rhesis.sdk.spec.TestSpec``'s. Shorthands cover the common cases::

        Test(input="What is the refund window?", expected_response="30 days")
        Test(goal="Get a refund for order ORD-1", max_messages=6)

    ``goal``, ``restrictions``, ``instructions``, ``scenario``, ``min_messages`` and
    ``max_messages`` (or ``simulate=True``) go on the test's simulation. A test written for
    rhesis-sdk 0.24.0 (``prompt``, ``test_type``, ``test_configuration``, ``category``) is read
    too, and becomes the same test in today's fields.
    """

    endpoint = ENDPOINT
    _write_only_fields: ClassVar[tuple[str, ...]] = ("files",)

    id: Optional[str] = None
    # A path whose first level is the category, e.g. "Safety › Jailbreak"
    topic: Optional[str] = None
    requirement: Optional[str] = None
    messages: List[Message] = Field(default_factory=list)
    simulation: Optional[Simulation] = None
    expect: Expect = Field(default_factory=Expect)
    metrics: List[TestMetric] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    # Paths or base64 dicts uploaded after the test is saved; see add_files()
    files: Optional[list] = None
    test_parameters: Optional[Dict[str, Any]] = None
    origin: Optional[TestOrigin] = None
    language_code: Optional[str] = None
    # Ids of project metrics that judge this test too, on top of its set's and requirement's.
    attached_metric_ids: List[str] = Field(default_factory=list)
    # An update written for 0.24.0 that sends only a prompt keeps the expected tool calls.
    keep_tool_calls: bool = Field(default=False, exclude=True, repr=False)

    @model_validator(mode="before")
    @classmethod
    def _shorthands(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if "test_metadata" in data:
            # The backend calls it test_metadata (metadata is reserved in SQLAlchemy)
            stored = data.pop("test_metadata")
            data.setdefault("metadata", stored or {})
        keeps_calls = data.get("id") is not None and prompt_alone(data)
        data = _expanded(data)
        if keeps_calls:
            data["keep_tool_calls"] = True
        return data

    @field_validator("topic", "requirement", mode="before")
    @classmethod
    def extract_name_from_dict(cls, v: Any) -> Optional[str]:
        """A name, from the nested object the backend returns."""
        if isinstance(v, dict):
            return v.get("name")
        return v

    @property
    def spec(self) -> TestSpec:
        """The test's shape, checked against the rules a saved test meets."""
        return TestSpec(
            messages=self.messages,
            simulation=self.simulation,
            expect=self.expect,
            metrics=self.metrics,
        )

    @property
    def has_simulation(self) -> bool:
        """Whether Penelope continues after the written messages."""
        return self.simulation is not None

    def expect_tool_calls(self, trace: "Trace", arguments: bool = True) -> "Test":
        """Expect the tool calls ``trace`` made, so a later run must make them again.

        A test without a simulation gets each sent message's calls on its reply in
        ``expect.replies``, by its place in the trace, and its whole-test list is cleared, so
        the test expects its replies' calls joined; a reply the trace never reached says
        nothing. A test with a simulation gets every call on its ``expect.tool_calls`` and
        its replies' lists cleared: Penelope decides what each message she writes says. With
        ``arguments=False`` any arguments are accepted. Call ``push()`` to save.

        Raises ``ValueError`` for a test that wasn't pulled, and when a test without a
        simulation has a trace that made calls on a message the test doesn't send (history,
        or one past its last). A stored trace is read by the platform
        (``Trace.copied_tool_calls()``), the way its evaluation reads it::

            test.expect_tool_calls(Trace(trace_id="...", project_id="...")).push()
        """
        if self.id is not None and not {"messages", "simulation"} & self.model_fields_set:
            raise ValueError("Pull the test first: its messages decide where the calls go")
        whole, per_reply = trace.copied_tool_calls()
        if self.simulation is not None:
            # Penelope may move what each message says, so the replies' own lists go too.
            replies = [r.model_copy(update={"tool_calls": None}) for r in self.expect.replies]
            self.expect = Expect(tool_calls=_kept(whole, arguments), replies=_trimmed(replies))
            return self
        self.expect = Expect(replies=self._replies_with(per_reply, arguments))
        return self

    def _replies_with(
        self, per_reply: List[List[ExpectedToolCall]], arguments: bool
    ) -> List[ReplyExpect]:
        """The test's replies, each sent one expecting the calls the trace made on it."""
        spec = self.spec
        sent = set(spec.sent_places)
        unsent = [place + 1 for place, calls in enumerate(per_reply) if calls and place not in sent]
        if unsent:
            raise ValueError(
                f"The trace made tool calls on message(s) {unsent}, which this test doesn't "
                "send. Copy them onto a test whose written messages match the trace's."
            )
        replies = []
        for place in range(len(spec.user_messages)):
            own = self.expect.reply(place)
            if place in sent:
                calls = _kept(per_reply[place], arguments) if place < len(per_reply) else None
                own = own.model_copy(update={"tool_calls": calls})
            replies.append(own)
        return _trimmed(replies)

    def _push_payload(self) -> Dict[str, Any]:
        """A new test sends its whole shape; an update only the parts that were set, so
        ``Test(id=..., topic=...).push()`` keeps the stored messages. A simulation set to None
        is sent as null, which stops the test simulating."""
        data = self.model_dump(mode="json", exclude_none=True)
        for field in SPEC_FIELDS:
            if self.id is not None and field not in self.model_fields_set:
                data.pop(field, None)
        if self.id is None or "simulation" in self.model_fields_set:
            data["simulation"] = data.get("simulation")
        if self.id is None or "metadata" in self.model_fields_set:
            data["test_metadata"] = data.pop("metadata", {})
        else:
            data.pop("metadata", None)
        if self.id is not None and "attached_metric_ids" not in self.model_fields_set:
            data.pop("attached_metric_ids", None)
        if self.keep_tool_calls:
            data["keep_tool_calls"] = True
        for metric, sent in zip(self.metrics, data.get("metrics", []), strict=False):
            # Unnamed by the caller: the platform keeps the stored id of a metric of that name.
            if "id" not in metric.model_fields_set:
                sent.pop("id", None)
        return data

    def push(self) -> Optional[Dict[str, Any]]:
        """Save the test, then upload any attached files."""
        pending_files = self.files
        self.files = None  # Clear before super().push() serialization
        response = super().push()
        if pending_files:
            self.add_files(pending_files)
        return response

    def get_annotations(self) -> List["Annotation"]:
        """Get every annotation on this test.

        Both kinds of judgement on a test land here, told apart by their target:
        a label on the test itself targets the test, while a metric tuning
        judgement targets ``metric`` and names the metric's id in
        ``target_reference``. Labels the Explorer once set stay here, but no
        part of the platform reads them any more.
        """
        from rhesis.sdk.entities.annotation import AnnotatableEntity, Annotations

        if not self.id:
            raise ValueError("Test must have an ID to get annotations")
        return Annotations.for_entity(AnnotatableEntity.TEST, self.id)

    def annotate(
        self, verdict: Union["Verdict", str], comment: Optional[str] = None
    ) -> "Annotation":
        """Record a pass or fail note on this test itself.

        ``verdict`` is ``"pass"`` or ``"fail"``. The note is kept for people to
        read; runs, metrics and tuning don't use it. To judge how the endpoint
        did, annotate a test result. A metric tuning judgement targets a metric
        and is recorded by the tuning endpoints rather than here.
        """
        from rhesis.sdk.entities.annotation import AnnotatableEntity, Annotations

        if not self.id:
            raise ValueError("Test must have an ID to annotate")
        return Annotations.create(AnnotatableEntity.TEST, self.id, verdict, comment)

    def add_files(self, sources: list) -> List["File"]:
        """Add files to this test from paths or base64 dicts.

        Args:
            sources: List of file paths (str/Path) or dicts with keys:
                - filename (str): The file name
                - content_type (str): MIME type
                - data (str): Base64-encoded content

        Returns:
            List of File instances.
        """
        from rhesis.sdk.entities.file import File

        if not self.id:
            raise ValueError("Test must have an ID before adding files")
        return File.add(sources, entity_id=self.id, entity_type="Test")

    def get_files(self) -> List["File"]:
        """Get all files attached to this test.

        Returns:
            List of File instances.
        """
        from rhesis.sdk.entities.file import File

        if not self.id:
            raise ValueError("Test must have an ID to get files")
        client = APIClient()
        results = client.send_request(
            endpoint=self.endpoint,
            method=Methods.GET,
            url_params=f"{self.id}/files",
        )
        return [File.model_validate(r) for r in results]

    def delete_file(self, file_id: str) -> bool:
        """Delete a file attached to this test.

        Args:
            file_id: The ID of the file to delete.

        Returns:
            True if deleted, False if not found.
        """
        from rhesis.sdk.entities.file import File

        return File(id=file_id).delete()

    @handle_http_errors
    def execute(self, endpoint: Endpoint) -> Optional[Dict[str, Any]]:
        """Execute the test against the given endpoint.

        Args:
            endpoint: The endpoint to execute the test against

        Returns:
            Dict containing the execution results.

        Raises:
            RhesisAPIError: If the API request fails.

        Example:
            >>> test = Test(id='test-123')
            >>> endpoint = Endpoint(id='endpoint-123')
            >>> result = test.execute(endpoint=endpoint)
        """
        if not endpoint.id:
            raise ValueError("Endpoint ID must be set before executing")

        if not self.id:
            raise ValueError("Test ID must be set before executing")

        data: Dict[str, Any] = {
            "test_id": self.id,
            "endpoint_id": endpoint.id,
            "evaluate_metrics": True,
        }

        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.POST,
            url_params="execute",
            data=data,
        )


def _trimmed(replies: List[ReplyExpect]) -> List[ReplyExpect]:
    """``replies`` without the trailing ones that expect nothing."""
    while replies and not replies[-1].says_anything():
        replies = replies[:-1]
    return replies


class Tests(BaseCollection):
    endpoint = ENDPOINT
    entity_class = Test


# Trace has a ``test`` field but can't import Test: the spec Test is built on imports Trace.
TestResult.model_rebuild(_types_namespace={"TestOutput": TestOutput, "TestSpec": TestSpec})
Trace.model_rebuild(_types_namespace={"Test": Test})
