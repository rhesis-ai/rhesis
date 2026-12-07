from __future__ import annotations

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
from rhesis.sdk.enums import TestOrigin, TestType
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


class TestConfiguration(BaseModel):
    goal: Optional[str] = None  # Required on multi-turn tests; single-turn tests have none
    instructions: str = ""  # Optional - how Penelope should conduct the test
    restrictions: str = ""  # Optional - forbidden requirements for the target
    scenario: str = ""  # Optional - contextual framing for the test
    max_turns: Optional[int] = None  # Maximum conversation turns (default: 10)
    min_turns: Optional[int] = None  # Minimum turns before early stopping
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
    endpoint = ENDPOINT
    _write_only_fields: ClassVar[tuple[str, ...]] = ("files",)

    # A path whose first level is the category, e.g. "Safety > Jailbreak"
    topic: Optional[str] = None
    requirement: Optional[str] = None
    prompt: Optional[Prompt] = None
    metadata: dict = {}
    id: Optional[str] = None
    test_configuration: Optional[TestConfiguration] = None
    test_type: Optional[TestType] = None
    files: Optional[list] = None
    test_parameters: Optional[Dict[str, Any]] = None
    origin: Optional[TestOrigin] = None
    language_code: Optional[str] = None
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
    def fold_category(cls, data: Any) -> Any:
        """Fold a category given apart (older code, older backends) into the topic path."""
        if not isinstance(data, dict) or "category" not in data:
            return data
        # Lazy: synthesizers import the entities, so a top-level import is a cycle
        from rhesis.sdk.synthesizers.content import topic_path

        data = dict(data)
        category = cls.extract_name_from_dict(data.pop("category"))
        data["topic"] = topic_path(category, cls.extract_name_from_dict(data.get("topic")))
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

    @field_validator("topic", "requirement", mode="before")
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
    def category(self) -> Optional[str]:
        """The topic path's first level."""
        from rhesis.sdk.synthesizers.content import topic_category

        return topic_category(self.topic)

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

        Raises ``ValueError`` for a test that isn't multi-turn when calls came after the
        trace's first turn: this test can only set its first turn's calls.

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
            if per_turn and any(per_turn[1:]):
                raise ValueError(
                    "The trace has tool calls after its first turn, but this test only sets "
                    "its first turn's calls. Copy them onto a multi-turn test (one with a "
                    "goal), or set each turn's calls on the test's turns."
                )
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
