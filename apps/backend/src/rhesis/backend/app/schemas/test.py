from datetime import datetime
from typing import Any, Dict, List, Optional, Union

from pydantic import UUID4, BaseModel, ConfigDict, Field, computed_field, field_validator
from pydantic.json_schema import SkipJsonSchema

from rhesis.backend.app.models.enums import TestOrigin
from rhesis.backend.app.schemas.base import MAX_BULK_ITEMS, Base, BulkIds, ServerIdentity
from rhesis.backend.app.schemas.references import (
    PromptReference,
    RequirementReference,
    TopicReference,
    TypeLookupReference,
)
from rhesis.backend.app.schemas.topic import TopicPath
from rhesis.backend.app.schemas.user import UserReference

try:
    from rhesis.sdk.spec import Expect, Simulation, TestMetric, Turn
except ImportError:  # the migrate image and Polyphemus load schemas without the SDK
    Expect = Simulation = TestMetric = Turn = Dict[str, Any]


class TestTag(Base, ServerIdentity):
    id: UUID4
    name: str

    model_config = ConfigDict(from_attributes=True)


# Test schemas
class TestBase(Base):
    prompt_id: Optional[UUID4] = None  # Optional for Multi-Turn tests
    test_type_id: Optional[UUID4] = None
    user_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    test_configuration: Optional[Dict] = None
    parent_id: Optional[UUID4] = None
    topic_id: Optional[UUID4] = None
    requirement_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    test_metadata: Optional[Dict[str, Any]] = None
    test_parameters: Optional[Dict[str, Any]] = None
    origin: Optional[TestOrigin] = None
    language_code: Optional[str] = None


class TestShape(BaseModel):
    """The test's shape (``rhesis.sdk.spec.TestSpec``). The old prompt / test_configuration /
    test_type fields are still accepted on writes and filled on reads."""

    turns: Optional[List[Turn]] = None
    simulation: Optional[Simulation] = None
    expect: Optional[Expect] = None
    metrics: Optional[List[TestMetric]] = None


class TestPromptCreate(BaseModel):
    content: str
    language_code: str = "en"
    expected_response: Optional[str] = None


class TestCreate(TestBase, TestShape):
    # Older clients send a category apart; it becomes the topic path's first level.
    category: SkipJsonSchema[Optional[str]] = None
    topic: Optional[TopicPath] = None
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


class TestUpdate(TestBase, TestShape):
    prompt_id: Optional[UUID4] = None
    category: SkipJsonSchema[Optional[str]] = None
    topic: Optional[TopicPath] = None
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


class Test(TestBase, TestShape, ServerIdentity):
    id: UUID4
    created_at: Union[datetime, str]
    updated_at: Union[datetime, str]
    # Response-only (not on TestBase) -- a client-settable metric_id would let
    # anyone hide a test from the list, or unhide a metric tuning case.
    metric_id: Optional[UUID4] = None

    model_config = ConfigDict(from_attributes=True)


# The detailed model with expanded relations. parent/source/organization/project: unused, excluded.
class TestDetail(Test):
    # Include the full related objects instead of just IDs
    counts: Optional[Dict[str, Any]] = None
    prompt: Optional[PromptReference] = None
    test_type: Optional[TypeLookupReference] = None
    user: Optional[UserReference] = None
    assignee: Optional[UserReference] = None
    owner: Optional[UserReference] = None
    topic: Optional[TopicReference] = None
    requirement: Optional[RequirementReference] = None
    tags: Optional[List[TestTag]] = []

    # Bridge until the release PR: SDK 0.23.1 won't push a pulled test without a category.
    @computed_field
    @property
    def category(self) -> Optional[str]:
        """The topic path's first level."""
        return self.topic.levels[0] if self.topic is not None and self.topic.levels else None


# Bulk creation models
class TestBulkCreate(TestShape):
    prompt: Optional[TestPromptCreate] = None  # Optional for Multi-Turn tests
    requirement: Optional[str] = None
    category: SkipJsonSchema[Optional[str]] = None
    topic: Optional[TopicPath] = None
    origin: Optional[TestOrigin] = None
    test_configuration: Optional[Dict[str, Any]] = None
    test_parameters: Optional[Dict[str, Any]] = None
    # Named like TestData's field; stored as the test's test_metadata.
    metadata: Optional[Dict[str, Any]] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    test_type: Optional[str] = None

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
    def validate_test_configuration(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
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
class TestExecuteRequest(TestShape):
    """
    Request schema for in-place test execution without worker/database persistence.

    Either provide test_id (to execute existing test) OR provide full test definition:
    its turns, simulation and expectations, or the old prompt / test_configuration.
    Requirement and topic are optional.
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

    # Labels of an inline test; the requirement picks the metrics it runs
    requirement: Optional[str] = None
    topic: Optional[TopicPath] = None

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

        if not (self.turns or self.simulation or self.prompt or self.test_configuration):
            raise ValueError(
                "When test_id is not provided, give the test's turns or simulation "
                "(or, in the old shape, a 'prompt' or a 'test_configuration' with a 'goal')"
            )

        # Cannot have both prompt and test_configuration with goal
        if self.prompt and self.test_configuration and self.test_configuration.get("goal"):
            raise ValueError(
                "Cannot provide both 'prompt' and 'test_configuration' with 'goal' in the "
                "old shape. Give the test's turns and simulation instead."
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


class SingleTurnTestExtraction(BaseModel):
    """LLM-extracted metadata for a single-turn test."""

    category: str
    topic: str


class RequirementPick(BaseModel):
    """The existing requirement a conversation tests, or None."""

    requirement: Optional[str] = None


class ConversationTestExtractionResponse(BaseModel):
    """Extracted test metadata from a conversation (without creating a test)."""

    test_type: str  # "Single-Turn" or "Multi-Turn"
    # An existing requirement's name, or "" when none fits.
    requirement: str
    # A topic path; its first level is what used to be the category.
    topic: str
    # Single-turn fields
    prompt_content: Optional[str] = None
    expected_response: Optional[str] = None
    # Multi-turn fields
    test_configuration: Optional[Dict[str, Any]] = None


class TestFacets(BaseModel):
    """Distinct filterable values across tests."""

    requirements: List[str]
    topics: List[str]
    test_types: List[str]
    # "scripted" and/or "simulated": what a run drawer offers for the set.
    facets: List[str] = []
