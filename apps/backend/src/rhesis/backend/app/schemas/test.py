from datetime import datetime
from typing import Any, ClassVar, Dict, List, Optional, Union

from pydantic import UUID4, BaseModel, ConfigDict, Field, field_validator, model_validator

from rhesis.backend.app.auth.capabilities import Permission, ResourceType
from rhesis.backend.app.schemas.base import MAX_BULK_ITEMS, Base, BulkIds, ServerIdentity
from rhesis.backend.app.schemas.kept_in_file import WithFileAffordances
from rhesis.backend.app.schemas.references import (
    CategoryReference,
    PromptReference,
    RequirementReference,
    StatusReference,
    TopicReference,
    TypeLookupReference,
)
from rhesis.backend.app.schemas.user import UserReference


class TestTag(Base, ServerIdentity):
    id: UUID4
    name: str

    model_config = ConfigDict(from_attributes=True)


# Test schemas
class TestBase(Base):
    prompt_id: Optional[UUID4] = None  # Optional for Multi-Turn tests
    test_type_id: Optional[UUID4] = None
    priority: Optional[int] = None
    user_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    test_configuration: Optional[Dict] = None
    parent_id: Optional[UUID4] = None
    topic_id: Optional[UUID4] = None
    requirement_id: Optional[UUID4] = None
    category_id: Optional[UUID4] = None
    status_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    test_metadata: Optional[Dict[str, Any]] = None
    test_parameters: Optional[Dict[str, Any]] = None


class TestPromptCreate(BaseModel):
    content: str
    language_code: str = "en"
    expected_response: Optional[str] = None


class TestCreate(TestBase):
    category: Optional[str] = None
    topic: Optional[str] = None
    requirement: Optional[str] = None
    prompt: Optional[TestPromptCreate] = None
    test_type: Optional[str] = None

    @field_validator("test_type")
    @classmethod
    def validate_test_type(cls, v: Optional[str]) -> Optional[str]:
        from rhesis.backend.app.schemas.validators import format_test_type

        return format_test_type(v)

    @field_validator("test_configuration")
    @classmethod
    def validate_test_configuration(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        from rhesis.backend.app.schemas.validators import validate_test_config_content

        return validate_test_config_content(v)


class TestUpdate(TestBase):
    prompt_id: Optional[UUID4] = None
    category: Optional[str] = None
    topic: Optional[str] = None
    requirement: Optional[str] = None
    prompt: Optional[TestPromptCreate] = None
    test_type: Optional[str] = None

    @field_validator("test_type")
    @classmethod
    def validate_test_type(cls, v: Optional[str]) -> Optional[str]:
        from rhesis.backend.app.schemas.validators import format_test_type

        return format_test_type(v)

    @field_validator("test_configuration")
    @classmethod
    def validate_test_configuration(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        from rhesis.backend.app.schemas.validators import validate_test_config_content

        return validate_test_config_content(v)


class Test(TestBase, ServerIdentity):
    id: UUID4
    created_at: Union[datetime, str]
    updated_at: Union[datetime, str]
    # Response-only (not on TestBase) -- a client-settable metric_id would let
    # anyone hide a test from the list, or unhide a metric tuning case.
    metric_id: Optional[UUID4] = None

    model_config = ConfigDict(from_attributes=True)


# The detailed model with expanded relations. parent/source/organization/project: unused, excluded.
class TestDetail(Test, WithFileAffordances):
    __resource_type__: ClassVar[Optional[str]] = ResourceType.TEST
    __file_actions__: ClassVar[tuple[str, ...]] = (
        Permission.Test.UPDATE,
        Permission.Test.DELETE,
    )

    # Include the full related objects instead of just IDs
    counts: Optional[Dict[str, Any]] = None
    prompt: Optional[PromptReference] = None
    test_type: Optional[TypeLookupReference] = None
    user: Optional[UserReference] = None
    assignee: Optional[UserReference] = None
    owner: Optional[UserReference] = None
    topic: Optional[TopicReference] = None
    requirement: Optional[RequirementReference] = None
    category: Optional[CategoryReference] = None
    status: Optional[StatusReference] = None
    tags: Optional[List[TestTag]] = []


# Bulk creation models
class TestBulkCreate(BaseModel):
    # Optional for Multi-Turn tests. A plain string is the prompt's content (see the
    # validator); naming str here puts that form in the OpenAPI and MCP schemas.
    prompt: Optional[Union[TestPromptCreate, str]] = None
    requirement: str
    category: str
    topic: str
    test_configuration: Optional[Dict[str, Any]] = None
    test_parameters: Optional[Dict[str, Any]] = None
    # Named like TestData's field; stored as the test's test_metadata.
    metadata: Optional[Dict[str, Any]] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    status: Optional[str] = None
    priority: Optional[int] = None
    test_type: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def as_agents_write_it(cls, data: Any) -> Any:
        from rhesis.backend.app.schemas.validators import normalise_bulk_test

        return normalise_bulk_test(data)

    @field_validator("test_type")
    @classmethod
    def validate_test_type(cls, v: Optional[str]) -> Optional[str]:
        from rhesis.backend.app.schemas.validators import format_test_type

        return format_test_type(v)

    @field_validator("assignee_id", "owner_id")
    @classmethod
    def validate_uuid(cls, v):
        if v is None or v == "" or (isinstance(v, str) and v.strip() == ""):
            return None
        # Additional validation for UUID format
        try:
            from uuid import UUID

            if isinstance(v, str):
                UUID(v)  # This will raise ValueError if invalid
            return v
        except (ValueError, TypeError):
            # If it's not a valid UUID, return None instead of raising an error
            return None

    @field_validator("test_configuration")
    @classmethod
    def validate_multi_turn_or_prompt(cls, v, info):
        """
        Validate that either:
        - prompt is provided (single-turn test), OR
        - test_configuration with goal is provided (multi-turn test)
        """
        prompt = info.data.get("prompt")

        if prompt:
            from rhesis.backend.app.schemas.validators import validate_test_config_content

            return validate_test_config_content(v)

        # If no prompt, must be multi-turn - validate goal exists
        if not v or not v.get("goal"):
            raise ValueError(
                "Either 'prompt' must be provided (for single-turn tests) "
                "or 'test_configuration' with 'goal' must be provided (for multi-turn tests)"
            )

        from rhesis.backend.app.schemas.validators import validate_test_config_content

        return validate_test_config_content(v)


class TestBulkCreateRequest(BaseModel):
    tests: List[TestBulkCreate] = Field(max_length=MAX_BULK_ITEMS)
    test_set_id: Optional[UUID4] = None


class TestBulkCreateResponse(BaseModel):
    success: bool
    total_tests: int
    message: str
    test_ids: List[UUID4] = []


class TestBulkDeleteRequest(BaseModel):
    test_ids: BulkIds


class TestBulkDeleteResponse(BaseModel):
    deleted_ids: List[str]
    not_found_ids: List[str]


# In-place test execution schemas
class TestExecuteRequest(BaseModel):
    """
    Request schema for in-place test execution without worker/database persistence.

    Either provide test_id (to execute existing test) OR provide full test definition.
    For new test definition, must provide:
    - For single-turn: prompt + requirement + topic + category
    - For multi-turn: test_configuration (with goal) + requirement + topic + category
    """

    # Option 1: Use existing test
    test_id: Optional[UUID4] = None

    # Required: Endpoint to execute against
    endpoint_id: UUID4

    # Optional: Control metric evaluation
    evaluate_metrics: bool = True

    # Option 2: Define test inline (required if test_id not provided)
    # For single-turn tests
    prompt: Optional[TestPromptCreate] = None

    # For multi-turn tests
    test_configuration: Optional[Dict[str, Any]] = None

    # Required metadata if test_id not provided
    requirement: Optional[str] = None
    topic: Optional[str] = None
    category: Optional[str] = None

    # Optional: Explicitly specify test type (otherwise auto-detected)
    test_type: Optional[str] = None  # "Single-Turn" or "Multi-Turn"

    @field_validator("test_type")
    @classmethod
    def validate_test_type(cls, v: Optional[str]) -> Optional[str]:
        from rhesis.backend.app.schemas.validators import format_test_type

        return format_test_type(v)

    @field_validator("test_configuration")
    @classmethod
    def validate_test_configuration(cls, v, info):
        """Validate multi-turn test configuration if provided."""
        from rhesis.backend.app.schemas.validators import validate_test_config_content

        return validate_test_config_content(v)

    def model_post_init(self, __context):
        """Validate that either test_id or test definition is provided."""
        # If test_id is provided, no need for other fields
        if self.test_id:
            return

        # If test_id not provided, must have test definition
        if not self.requirement or not self.topic or not self.category:
            raise ValueError(
                "When test_id is not provided, requirement, topic, and category are required"
            )

        # Must have either prompt (single-turn) or test_configuration (multi-turn)
        if not self.prompt and not self.test_configuration:
            raise ValueError(
                "When test_id is not provided, either 'prompt' (for single-turn) or "
                "'test_configuration' with 'goal' (for multi-turn) must be provided"
            )

        # Cannot have both prompt and test_configuration with goal
        if self.prompt and self.test_configuration and self.test_configuration.get("goal"):
            raise ValueError(
                "Cannot provide both 'prompt' (single-turn) and 'test_configuration' "
                "with 'goal' (multi-turn). Choose one test type."
            )


class TestExecuteResponse(BaseModel):
    """
    Response schema for in-place test execution.
    Mirrors TestResult schema structure for consistency.
    """

    test_id: str
    prompt_id: Optional[str] = None
    execution_time: float  # Milliseconds
    test_output: Optional[Union[str, Dict[str, Any]]] = None  # Always returned
    test_metrics: Optional[Dict[str, Any]] = None  # Only if evaluate_metrics=True
    status: str  # "Pass", "Fail", "Error", or "Pending"
    test_configuration: Optional[Dict[str, Any]] = None  # For multi-turn tests

    model_config = ConfigDict(from_attributes=True)


# Conversation-to-test schemas
class ConversationMessage(BaseModel):
    """A single message in a conversation."""

    role: str  # "user" or "assistant"
    content: str


class ConversationToTestRequest(BaseModel):
    """Request to create a test from a playground conversation.

    For multi-turn: pass the full conversation (2+ messages).
    For single-turn: pass the user message and optionally
    the assistant response (2 messages).
    """

    messages: List[ConversationMessage]
    endpoint_id: Optional[UUID4] = None
    test_type: Optional[str] = "Multi-Turn"  # "Single-Turn" or "Multi-Turn"

    @field_validator("test_type")
    @classmethod
    def validate_test_type(cls, v: Optional[str]) -> Optional[str]:
        from rhesis.backend.app.schemas.validators import format_test_type

        return format_test_type(v)


class RequirementPick(BaseModel):
    """The existing requirement a conversation tests, or None."""

    requirement: Optional[str] = None


class SingleTurnTestExtraction(BaseModel):
    """LLM-extracted metadata for a single-turn test."""

    category: str
    topic: str


class ConversationTestExtractionResponse(BaseModel):
    """Extracted test metadata from a conversation (without creating a test)."""

    test_type: str  # "Single-Turn" or "Multi-Turn"
    requirement: str
    category: str
    topic: str
    # Single-turn fields
    prompt_content: Optional[str] = None
    expected_response: Optional[str] = None
    # Multi-turn fields
    test_configuration: Optional[Dict[str, Any]] = None


class TestFacets(BaseModel):
    """Distinct filterable values across tests."""

    requirements: List[str]
    categories: List[str]
    topics: List[str]
    test_types: List[str]
