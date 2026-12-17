from datetime import datetime
from typing import Any, Dict, List, Optional, Union

from pydantic import UUID4, BaseModel, ConfigDict, Field, field_serializer, field_validator

from rhesis.backend.app.models.enums import TestOrigin
from rhesis.backend.app.schemas.base import MAX_BULK_ITEMS, Base, BulkIds, ServerIdentity
from rhesis.backend.app.schemas.references import RequirementReference, TopicReference
from rhesis.backend.app.schemas.replaced_fields import RefusesOldTestFields, RefusesReplaced
from rhesis.backend.app.schemas.topic import TopicPath
from rhesis.backend.app.schemas.user import UserReference

try:
    from rhesis.sdk.spec import Expect, Facet, Simulation, TestMetric, TestOutput, Turn
except ImportError:  # the migrate image and Polyphemus load schemas without the SDK
    Expect = Simulation = TestMetric = TestOutput = Turn = Dict[str, Any]
    Facet = str


class TestTag(Base, ServerIdentity):
    id: UUID4
    name: str

    model_config = ConfigDict(from_attributes=True)


# Test schemas
class TestBase(Base):
    user_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    parent_id: Optional[UUID4] = None
    topic_id: Optional[UUID4] = None
    requirement_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    test_metadata: Optional[Dict[str, Any]] = None
    test_parameters: Optional[Dict[str, Any]] = None
    origin: Optional[TestOrigin] = None
    language_code: Optional[str] = None


class TestShape(BaseModel):
    """The test's shape (``rhesis.sdk.spec.TestSpec``)."""

    turns: Optional[List[Turn]] = None
    simulation: Optional[Simulation] = None
    expect: Optional[Expect] = None
    metrics: Optional[List[TestMetric]] = None


class TestCreate(RefusesOldTestFields, TestBase, TestShape):
    topic: Optional[TopicPath] = None
    requirement: Optional[str] = None


class TestUpdate(RefusesOldTestFields, TestBase, TestShape):
    topic: Optional[TopicPath] = None
    requirement: Optional[str] = None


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
    user: Optional[UserReference] = None
    assignee: Optional[UserReference] = None
    owner: Optional[UserReference] = None
    topic: Optional[TopicReference] = None
    requirement: Optional[RequirementReference] = None
    tags: Optional[List[TestTag]] = []


# Bulk creation models
class TestBulkCreate(RefusesOldTestFields, TestShape):
    requirement: Optional[str] = None
    topic: Optional[TopicPath] = None
    origin: Optional[TestOrigin] = None
    language_code: Optional[str] = None
    test_parameters: Optional[Dict[str, Any]] = None
    # Named like TestData's field; stored as the test's test_metadata.
    metadata: Optional[Dict[str, Any]] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None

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
class TestExecuteRequest(RefusesOldTestFields, TestShape):
    """In-place test execution, without a worker or a stored result: an existing test by
    ``test_id``, or a test described inline by its shape."""

    test_id: Optional[UUID4] = None
    endpoint_id: UUID4
    evaluate_metrics: bool = True
    # Labels of an inline test; the requirement picks the metrics it runs
    requirement: Optional[str] = None
    topic: Optional[TopicPath] = None

    def model_post_init(self, __context):
        if not self.test_id and not (self.turns or self.simulation):
            raise ValueError("When test_id is not provided, give the test's turns or simulation")


class TestExecuteResponse(BaseModel):
    """
    Response schema for in-place test execution.
    Mirrors TestResult schema structure for consistency.
    """

    test_id: str
    execution_time: float  # Milliseconds
    test_output: Optional[TestOutput] = None
    test_metrics: Optional[Dict[str, Any]] = None  # Only if evaluate_metrics=True
    status: str  # "Pass", "Fail", "Error", or "Pending"

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("test_output")
    def _stored_shape(self, output: Any) -> Any:
        # The same JSON a stored result's test_output holds.
        return output.dumped() if hasattr(output, "dumped") else output


# Conversation-to-test schemas
class ConversationMessage(BaseModel):
    """A single message in a conversation."""

    role: str  # "user" or "assistant"
    content: str


class ConversationToTestRequest(RefusesReplaced):
    """A playground conversation to draft a test from: a scripted test of its first exchange,
    or a simulated one that reproduces the whole conversation (2+ messages)."""

    replaced_fields = {"test_type": 'facet: send "scripted" or "simulated"'}

    messages: List[ConversationMessage]
    endpoint_id: Optional[UUID4] = None
    facet: Facet = "simulated"


class TopicExtraction(BaseModel):
    """LLM-extracted topic path for a scripted test."""

    category: str
    topic: str


class RequirementPick(BaseModel):
    """The existing requirement a conversation tests, or None."""

    requirement: Optional[str] = None


class ConversationTestExtractionResponse(TestShape):
    """A drafted test (without creating it), for the user to review before saving."""

    # An existing requirement's name, or "" when none fits.
    requirement: str
    topic: str


class TestFacets(BaseModel):
    """Distinct filterable values across tests."""

    requirements: List[str]
    topics: List[str]
    # "scripted" and/or "simulated": what a run drawer offers for the set.
    facets: List[str] = []
