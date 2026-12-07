from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, Dict, List, Optional, Union

from pydantic import Field, field_validator, model_validator

if TYPE_CHECKING:
    from rhesis.sdk.entities.annotation import Annotation, Verdict
    from rhesis.sdk.entities.file import File

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors
from rhesis.sdk.entities.endpoint import Endpoint
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.enums import TestOrigin
from rhesis.sdk.metrics.expectations import ExpectedToolCall
from rhesis.sdk.spec import Expect, Facet, Simulation, TestMetric, TestSpec, Turn

ENDPOINT = Endpoints.TESTS

#: The fields that describe the test itself, as ``rhesis.sdk.spec.TestSpec`` has them.
SPEC_FIELDS = ("turns", "simulation", "expect", "metrics")
#: Shorthands for a one-turn question.
_TURN_SHORTHANDS = ("input", "expected_response")
#: Shorthands for the test's own expectations.
_EXPECT_SHORTHANDS = ("goal", "restrictions")
#: Shorthands for a simulation; any of them, or ``simulate=True``, makes the test simulate.
_SIMULATION_SHORTHANDS = ("instructions", "scenario", "min_turns", "max_turns")


def _kept(calls: List[ExpectedToolCall], arguments: bool) -> List[ExpectedToolCall]:
    return calls if arguments else [call.without_arguments() for call in calls]


def _with_calls(turn: Turn, calls: Optional[List[ExpectedToolCall]]) -> Turn:
    return turn.model_copy(update={"expect": turn.expect.model_copy(update={"tool_calls": calls})})


def _given(data: Dict[str, Any], names: tuple) -> Dict[str, Any]:
    """The shorthands among ``names`` that ``data`` sets, removed from it."""
    values = {name: data.pop(name) for name in names if name in data}
    return {name: value for name, value in values.items() if value is not None}


def _refuse_both(data: Dict[str, Any], field: str, shorthands: Dict[str, Any]) -> None:
    if data.get(field) is not None:
        raise ValueError(f"Pass {', '.join(sorted(shorthands))} or {field}, not both")


def _expanded(data: Dict[str, Any]) -> Dict[str, Any]:
    """``data`` with its shorthands written out as turns, expect and simulation."""
    turn = _given(data, _TURN_SHORTHANDS)
    expect = _given(data, _EXPECT_SHORTHANDS)
    simulation = _given(data, _SIMULATION_SHORTHANDS)
    simulate = data.pop("simulate", None)
    if turn:
        _refuse_both(data, "turns", turn)
        if "input" not in turn:
            raise ValueError("expected_response needs an input")
        response = turn.get("expected_response")
        data["turns"] = [{"input": turn["input"], "expect": {"response": response}}]
    if expect:
        current = data.get("expect") or {}
        if isinstance(current, Expect):
            current = current.model_dump(exclude_none=True)
        clash = sorted(name for name in expect if current.get(name) is not None)
        if clash:
            raise ValueError(f"Pass {', '.join(clash)} once, not also in expect")
        data["expect"] = {**current, **expect}
    if simulate is False and simulation:
        raise ValueError(f"{', '.join(sorted(simulation))} only apply to a test that simulates")
    if simulate or simulation:
        _refuse_both(data, "simulation", simulation or {"simulate": simulate})
        data["simulation"] = simulation
    return data


class Test(BaseEntity):
    """A test: written turns, what it expects, an optional simulation and its own metrics,
    with the labels it is filed under.

    The shape is ``rhesis.sdk.spec.TestSpec``'s. Shorthands cover the common cases::

        Test(input="What is the refund window?", expected_response="30 days")
        Test(goal="Get a refund for order ORD-1", simulate=True, max_turns=6)

    ``goal`` and ``restrictions`` go on the test's ``expect``; ``instructions``,
    ``scenario``, ``min_turns`` and ``max_turns`` (or ``simulate=True``) make it simulate.
    """

    endpoint = ENDPOINT
    _write_only_fields: ClassVar[tuple[str, ...]] = ("files",)

    id: Optional[str] = None
    # A path whose first level is the category, e.g. "Safety › Jailbreak"
    topic: Optional[str] = None
    requirement: Optional[str] = None
    turns: List[Turn] = Field(default_factory=list)
    simulation: Optional[Simulation] = None
    expect: Expect = Field(default_factory=Expect)
    metrics: List[TestMetric] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    # Paths or base64 dicts uploaded after the test is saved; see add_files()
    files: Optional[list] = None
    test_parameters: Optional[Dict[str, Any]] = None
    origin: Optional[TestOrigin] = None
    language_code: Optional[str] = None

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
        return _expanded(data)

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
            turns=self.turns, simulation=self.simulation, expect=self.expect, metrics=self.metrics
        )

    @property
    def facet(self) -> Facet:
        """Scripted, or Simulated when Penelope continues after the written turns."""
        return Facet.SIMULATED if self.simulation is not None else Facet.SCRIPTED

    def expect_tool_calls(self, trace: "Trace", arguments: bool = True) -> "Test":
        """Expect the tool calls ``trace`` made, so a later run must make them again.

        A scripted test gets each written turn's calls on that turn, by its place in the
        trace, and its list for the whole conversation is cleared, so the conversation
        expects its turns' calls joined; a turn the trace never reached says nothing. A
        simulated test gets every call on its
        ``expect.tool_calls``: Penelope decides what each simulated turn says. With
        ``arguments=False`` any arguments are accepted. Call ``push()`` to save.

        Raises ``ValueError`` when a scripted test's trace made calls on a turn the test
        doesn't send (a given turn, or one past its last turn).

        A stored trace is read by the platform (``Trace.copied_tool_calls()``), the way its
        evaluation reads it.

            test.expect_tool_calls(Trace(trace_id="...", project_id="...")).push()
        """
        whole, per_turn = trace.copied_tool_calls()
        if self.simulation is not None:
            self.expect = self.expect.model_copy(update={"tool_calls": _kept(whole, arguments)})
            return self
        by_place = per_turn if per_turn is not None else [whole]
        unsent = [
            place + 1
            for place, calls in enumerate(by_place)
            if calls and (place >= len(self.turns) or self.turns[place].is_given)
        ]
        if unsent:
            raise ValueError(
                f"The trace made tool calls on turn(s) {unsent}, which this test doesn't send. "
                "Copy them onto a test whose written turns match the trace's."
            )
        self.turns = [
            turn
            if turn.is_given
            else _with_calls(
                turn, _kept(by_place[place], arguments) if place < len(by_place) else None
            )
            for place, turn in enumerate(self.turns)
        ]
        self.expect = self.expect.model_copy(update={"tool_calls": None})
        return self

    def _push_payload(self) -> Dict[str, Any]:
        """A new test sends its whole shape; an update only the parts that were set, so
        ``Test(id=..., topic=...).push()`` keeps the stored turns. A simulation set to None
        is sent as null, which stops the test simulating."""
        data = self.model_dump(mode="json", exclude_none=True)
        for field in SPEC_FIELDS:
            if self.id is not None and field not in self.model_fields_set:
                data.pop(field, None)
            elif getattr(self, field) is None:
                data[field] = None
        if self.id is None or "metadata" in self.model_fields_set:
            data["test_metadata"] = data.pop("metadata", {})
        else:
            data.pop("metadata", None)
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
        an explorer label someone set by hand targets the test itself, while a
        metric tuning judgement targets ``metric`` and names the metric's id in
        ``target_reference``.
        """
        from rhesis.sdk.entities.annotation import AnnotatableEntity, Annotations

        if not self.id:
            raise ValueError("Test must have an ID to get annotations")
        return Annotations.for_entity(AnnotatableEntity.TEST, self.id)

    def annotate(
        self, verdict: Union["Verdict", str], comment: Optional[str] = None
    ) -> "Annotation":
        """Label this test, the way a person labels one in the Explorer.

        ``verdict`` is ``"pass"`` or ``"fail"``. This judges the test itself; a
        metric tuning judgement targets a metric and is recorded by the tuning
        endpoints rather than here.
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


class Tests(BaseCollection):
    endpoint = ENDPOINT
    entity_class = Test


# Trace has a ``test`` field but can't import Test: the spec Test is built on imports Trace.
Trace.model_rebuild(_types_namespace={"Test": Test})
