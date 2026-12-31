from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, ClassVar, Dict, List, Optional, Union

from pydantic import BaseModel, field_validator, model_validator

if TYPE_CHECKING:
    from rhesis.sdk.entities.annotation import Annotation, Verdict
    from rhesis.sdk.entities.file import File
    from rhesis.sdk.entities.trace import Trace

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors
from rhesis.sdk.entities.endpoint import Endpoint
from rhesis.sdk.entities.prompt import Prompt
from rhesis.sdk.enums import TestType
from rhesis.sdk.metrics.expectations import ExpectedToolCall

ENDPOINT = Endpoints.TESTS

# Test fields that are folded into test_configuration.
_CONFIGURATION_FIELDS = (
    "goal",
    "instructions",
    "restrictions",
    "scenario",
    "max_turns",
    "min_turns",
    "expected_tool_calls",
    "expected_tool_calls_per_turn",
)

# Expected tool calls a test may carry beside test_configuration.
_TOOL_CALL_FIELDS = ("expected_tool_calls", "expected_tool_calls_per_turn")


#: Shorthands ``Test(...)`` takes for a turn limit, and the field each one fills.
_LIMIT_SHORTHANDS = {"min_messages": "min_turns", "max_messages": "max_turns"}

_KEY_PATTERN = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_MAX_KEY_LENGTH = 100
KEY_HINT = "lower-case letters, digits, '-', '_' and '.', such as refund-twice"


def is_key(value: str) -> bool:
    return len(value) <= _MAX_KEY_LENGTH and _KEY_PATTERN.fullmatch(value) is not None


def check_key(value: Optional[str]) -> Optional[str]:
    if value is not None and not is_key(value):
        raise ValueError(f"{value!r} is not a key: use {KEY_HINT}")
    return value


def _with_response(prompt: Any, response: str) -> Prompt:
    """An expected response beside a prompt is the prompt's; the prompt's own one wins."""
    if prompt is None:
        raise ValueError("expected_response needs an input")
    prompt = Prompt.model_validate(prompt)
    if prompt.expected_response is not None:
        return prompt
    return prompt.model_copy(update={"expected_response": response})


def _expand_shorthands(data: Dict[str, Any]) -> Dict[str, Any]:
    """``input``, ``expected_response``, ``min_messages`` and ``max_messages`` written out."""
    data = dict(data)
    message = data.pop("input", None)
    response = data.pop("expected_response", None)
    if message is not None:
        if data.get("prompt") is not None:
            raise ValueError("Pass input or prompt, not both")
        data["prompt"] = Prompt(content=message, expected_response=response)
    elif response is not None:
        data["prompt"] = _with_response(data.get("prompt"), response)
    for shorthand, field in _LIMIT_SHORTHANDS.items():
        limit = data.pop(shorthand, None)
        if limit is None:
            continue
        if data.get(field) is not None:
            raise ValueError(f"Pass {shorthand} or {field}, not both")
        data[field] = limit
    return data


class TestConfiguration(BaseModel):
    goal: Optional[str] = None  # Required on multi-turn tests; single-turn tests have none
    instructions: str = ""  # Optional - how Penelope should conduct the test
    restrictions: str = ""  # Optional - forbidden requirements for the target
    scenario: str = ""  # Optional - contextual framing for the test
    max_turns: Optional[int] = None  # Maximum conversation turns (default: 10)
    min_turns: Optional[int] = None  # Turns to complete before the conversation may end
    # The tools the endpoint should call, in order; read by ToolCallTrajectory
    expected_tool_calls: Optional[List[ExpectedToolCall]] = None
    # A multi-turn test's calls turn by turn: item i is turn i+1's, None where it doesn't say
    expected_tool_calls_per_turn: Optional[List[Optional[List[ExpectedToolCall]]]] = None

    def to_payload(self) -> Dict[str, Any]:
        """The fields that are set: a single-turn test's has no goal, and the backend reads
        a goal as a multi-turn test."""
        payload = self.model_dump(mode="json", exclude_none=True)
        if not self.goal:
            payload = {key: value for key, value in payload.items() if value != ""}
        return payload


def _kept(calls: List[ExpectedToolCall], arguments: bool) -> List[ExpectedToolCall]:
    return calls if arguments else [call.without_arguments() for call in calls]


class Test(BaseEntity):
    """A test: one message, or a goal that a simulated user works towards::

    Test(input="How long is the free trial?", expected_response="21 days")
    Test(goal="Get order ORD-1 refunded twice", max_messages=6)
    """

    endpoint = ENDPOINT
    _push_required_fields: ClassVar[tuple[str, ...]] = ("category", "requirement")
    _write_only_fields: ClassVar[tuple[str, ...]] = ("files",)

    # Names the test for good in a test set kept as a file.
    key: Optional[str] = None
    category: Optional[str] = None
    topic: Optional[str] = None
    requirement: Optional[str] = None
    prompt: Optional[Prompt] = None
    metadata: dict = {}
    id: Optional[str] = None
    test_configuration: Optional[TestConfiguration] = None
    test_type: Optional[TestType] = None
    files: Optional[list] = None
    test_parameters: Optional[Dict[str, Any]] = None
    # Convenience fields that build test_configuration if not provided
    goal: Optional[str] = None
    instructions: Optional[str] = None
    restrictions: Optional[str] = None
    scenario: Optional[str] = None
    max_turns: Optional[int] = None
    min_turns: Optional[int] = None
    expected_tool_calls: Optional[List[Any]] = None
    expected_tool_calls_per_turn: Optional[List[Any]] = None

    @model_validator(mode="before")
    @classmethod
    def build_test_configuration(cls, data: Any) -> Any:
        """Build test_configuration from separate fields if not already provided.

        This allows users to provide goal, instructions, restrictions, and scenario
        as separate fields instead of constructing TestConfiguration manually.
        """
        if not isinstance(data, dict):
            return data
        data = _expand_shorthands(data)

        # If test_configuration already provided, use it and remove separate fields
        if "test_configuration" in data and data["test_configuration"] is not None:
            config = data["test_configuration"]
            for key in _TOOL_CALL_FIELDS:
                calls = data.get(key)
                if calls is None:
                    continue
                if isinstance(config, TestConfiguration):
                    config = config.model_dump(exclude_none=True)
                if config.get(key) is not None:
                    raise ValueError(f"Pass {key} either in test_configuration or beside it.")
                config = {**config, key: calls}
                data["test_configuration"] = config
            # Remove the separate fields if they exist
            for field in _CONFIGURATION_FIELDS:
                data.pop(field, None)
            return data

        # Build test_configuration from separate fields if goal is provided
        goal = data.get("goal")
        config_data: Dict[str, Any] = {}
        if goal:
            config_data = {
                "goal": goal,
                "instructions": data.get("instructions", ""),
                "restrictions": data.get("restrictions", ""),
                "scenario": data.get("scenario", ""),
            }
            # Include turn parameters if provided
            if data.get("max_turns") is not None:
                config_data["max_turns"] = data["max_turns"]
            if data.get("min_turns") is not None:
                config_data["min_turns"] = data["min_turns"]
        for key in _TOOL_CALL_FIELDS:
            if data.get(key) is not None:
                config_data[key] = data[key]
        if config_data:
            data["test_configuration"] = config_data
            for field in _CONFIGURATION_FIELDS:
                data.pop(field, None)

        return data

    @model_validator(mode="before")
    @classmethod
    def map_test_metadata(cls, data: Any) -> Any:
        """Map test_metadata from backend response to metadata.

        The backend uses 'test_metadata' (to avoid SQLAlchemy reserved name),
        but the SDK uses 'metadata' for consistency.
        """
        if isinstance(data, dict):
            # If test_metadata exists and metadata doesn't, copy it over
            if "test_metadata" in data and "metadata" not in data:
                data["metadata"] = data.pop("test_metadata") or {}
            elif "test_metadata" in data:
                # Remove test_metadata if metadata already exists
                data.pop("test_metadata", None)
        return data

    @field_validator("key")
    @classmethod
    def _valid_key(cls, value: Optional[str]) -> Optional[str]:
        return check_key(value)

    @field_validator("category", "topic", "requirement", mode="before")
    @classmethod
    def extract_name_from_dict(cls, v: Any) -> Optional[str]:
        """Extract name from nested dict if backend returns full object.

        Handles:
        - None: returns None
        - str: returns as-is
        - dict: extracts 'name' key (backend API response format)
        """
        if v is None:
            return None
        if isinstance(v, str):
            return v
        if isinstance(v, dict):
            return v.get("name")
        return v

    @field_validator("test_type", mode="before")
    @classmethod
    def extract_test_type(cls, v: Any) -> Optional[str]:
        """Extract type_value from nested dict if backend returns full TypeLookup object.

        Handles:
        - None: returns None
        - TestType enum: returns the enum value string
        - str: returns as-is (Pydantic handles enum conversion)
        - dict: extracts 'type_value' key (backend API response format)
        """
        if v is None:
            return None
        if isinstance(v, TestType):
            return v.value
        if isinstance(v, str):
            return v
        if isinstance(v, dict):
            return v.get("type_value")
        return v

    def model_dump(self, **kwargs):
        """Send only the test_configuration fields that are set."""
        d = super().model_dump(**kwargs)
        if isinstance(d.get("test_configuration"), dict) and self.test_configuration:
            d["test_configuration"] = self.test_configuration.to_payload()
        return d

    @property
    def is_multi_turn(self) -> bool:
        """Whether this is a multi-turn test: its type says so, or it has a goal."""
        if self.test_type is not None:
            return TestType(self.test_type) is TestType.MULTI_TURN
        return bool(self.test_configuration and self.test_configuration.goal)

    def expect_tool_calls(self, trace: "Trace", arguments: bool = True) -> "Test":
        """Expect the tool calls ``trace`` made, so a later run must make them again.

        A single-turn test gets ``expected_tool_calls``. A multi-turn test gets
        ``expected_tool_calls_per_turn``, and its list for the whole conversation is
        cleared, so the conversation expects its turns' calls joined. With
        ``arguments=False`` any arguments are accepted. Call ``push()`` to save.

        A stored trace is read by the platform (``Trace.copied_tool_calls()``), the way its
        evaluation reads it.

            test.expect_tool_calls(Trace(trace_id="...", project_id="...")).push()
        """
        config = self.test_configuration or TestConfiguration()
        whole, per_turn = trace.copied_tool_calls()
        if self.is_multi_turn:
            turns = per_turn or [whole]
            update = {
                "expected_tool_calls": None,
                "expected_tool_calls_per_turn": [_kept(calls, arguments) for calls in turns],
            }
        else:
            update = {"expected_tool_calls": _kept(whole, arguments)}
        self.test_configuration = config.model_copy(update=update)
        return self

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
