from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from pydantic import UUID4, BaseModel, ConfigDict, Field, field_serializer, field_validator
from pydantic.json_schema import SkipJsonSchema

from rhesis.backend.app.models.enums import TestOrigin
from rhesis.backend.app.schemas.base import MAX_BULK_ITEMS, Base, BulkIds, ServerIdentity
from rhesis.backend.app.schemas.references import RequirementReference, TopicReference
from rhesis.backend.app.schemas.replaced_fields import (
    ReadsReleasedTest,
    RefusesReplaced,
    is_simulated_type,
    prompt_alone,
)
from rhesis.backend.app.schemas.topic import TopicPath
from rhesis.backend.app.schemas.user import UserReference

try:
    from rhesis.sdk.spec import Expect, Message, Simulation, TestMetric, TestOutput
except ImportError:  # the migrate image and Polyphemus load schemas without the SDK
    Expect = Message = Simulation = TestMetric = TestOutput = Dict[str, Any]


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

    messages: Optional[List[Message]] = None
    simulation: Optional[Simulation] = None
    expect: Optional[Expect] = None
    metrics: Optional[List[TestMetric]] = None


class AttachedMetric(BaseModel):
    """A project metric attached to one test."""

    id: UUID4
    name: str
    description: Optional[str] = None
    backend: Optional[str] = None
    score_type: Optional[str] = None


class MetricSourceKind(str, Enum):
    """Where a metric that judges a test comes from, on the test's Evaluation tab."""

    PROJECT = "project"
    TEST_SET = "test_set"
    REQUIREMENT = "requirement"
    TEST = "test"


class MetricSource(BaseModel):
    kind: MetricSourceKind
    id: Optional[UUID4] = None
    name: Optional[str] = None


class TestEvaluationMetric(BaseModel):
    """One metric that judges a test, with every place it comes from."""

    metric: AttachedMetric
    sources: List[MetricSource]
    # One of the test's own metrics, stored on the test rather than in the project.
    own: bool = False
    # What the metric reads from the test: "response", "tool_calls", "goal".
    needs: List[str] = []


class TestCreate(ReadsReleasedTest, TestBase, TestShape):
    topic: Optional[TopicPath] = None
    requirement: Optional[str] = None
    # Project metrics judged on this test as well as its set's or requirement's.
    attached_metric_ids: Optional[List[UUID4]] = None


class TestUpdate(ReadsReleasedTest, TestBase, TestShape):
    @classmethod
    def _convert(cls, data: Dict[str, Any]) -> Dict[str, Any]:
        if data.get("category") and not data.get("topic"):
            # Alone it would replace the whole topic path.
            raise ValueError("category needs a topic: it is now the topic path's first level")
        keeps_calls = prompt_alone(data)
        kind = data.get("test_type")
        data = super()._convert(data)
        if keeps_calls:
            data["keep_tool_calls"] = True
        if kind is not None and not {"messages", "simulation"} & data.keys():
            data["released_simulates"] = is_simulated_type(kind)
        return data

    # 0.24.0 kept a test's expected tool calls apart from its prompt, so an update that sent
    # only the prompt kept them. Set by ``_convert`` here, or by the SDK's own.
    keep_tool_calls: SkipJsonSchema[bool] = Field(False, exclude=True)
    # A 0.24.0 ``test_type`` sent without the rest of the test: fine when it already is that.
    released_simulates: SkipJsonSchema[Optional[bool]] = Field(None, exclude=True)

    topic: Optional[TopicPath] = None
    requirement: Optional[str] = None
    # Replaces the test's attached metrics; left out, they stay.
    attached_metric_ids: Optional[List[UUID4]] = None
    attached_metrics: Optional[List[str]] = Field(
        None,
        description="Names of project metrics to attach, replacing the attached list",
    )


class Test(TestBase, TestShape, ServerIdentity):
    id: UUID4
    created_at: Union[datetime, str]
    updated_at: Union[datetime, str]
    # Response-only (not on TestBase) -- a client-settable metric_id would let
    # anyone hide a test from the list, or unhide a metric tuning case.
    metric_id: Optional[UUID4] = None
    attached_metric_ids: List[UUID4] = []
    attached_metrics: List[AttachedMetric] = []

    model_config = ConfigDict(from_attributes=True)

    @field_validator("attached_metrics", mode="before")
    @classmethod
    def _metric_rows(cls, value: Any) -> Any:
        return [attached_metric(m) for m in value or []]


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
class TestBulkCreate(ReadsReleasedTest, TestShape):
    requirement: Optional[str] = None
    topic: Optional[TopicPath] = None
    origin: Optional[TestOrigin] = None
    language_code: Optional[str] = None
    test_parameters: Optional[Dict[str, Any]] = None
    # Named like TestData's field; stored as the test's test_metadata.
    metadata: Optional[Dict[str, Any]] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    attached_metric_ids: Optional[List[UUID4]] = None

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
class TestExecuteRequest(ReadsReleasedTest, TestShape):
    """In-place test execution, without a worker or a stored result: an existing test by
    ``test_id``, or a test described inline by its shape."""

    test_id: Optional[UUID4] = None
    endpoint_id: UUID4
    evaluate_metrics: bool = True
    # Labels of an inline test; the requirement picks the metrics it runs
    requirement: Optional[str] = None
    topic: Optional[TopicPath] = None

    def model_post_init(self, __context):
        if not self.test_id and not (self.messages or self.simulation):
            raise ValueError("When test_id is not provided, give the test's messages or simulation")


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
    """A conversation to draft a test from: its messages written out, the earlier ones as
    history, or a simulation that reproduces it (2+ messages)."""

    replaced_fields = {
        "facet": "has_simulation: true for a simulation, false for written messages",
    }

    @classmethod
    def _convert(cls, data: Dict[str, Any]) -> Dict[str, Any]:
        # 0.24.0's name for it.
        test_type = data.pop("test_type", None)
        if test_type is not None:
            data.setdefault("has_simulation", is_simulated_type(test_type))
        return data

    messages: List[ConversationMessage]
    endpoint_id: Optional[UUID4] = None
    has_simulation: bool = True


class TopicExtraction(BaseModel):
    """LLM-extracted topic path for a written test."""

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
    # False and/or True: whether tests without and with a simulation are there.
    has_simulation: List[bool] = []


def attached_metric(metric: Any) -> Any:
    """A metric row as an ``AttachedMetric``; anything else as it is."""
    if isinstance(metric, (dict, AttachedMetric)):
        return metric
    backend = getattr(metric, "backend_type", None)
    score_type = getattr(metric, "score_type", None)
    return {
        "id": metric.id,
        "name": metric.name,
        "description": metric.description,
        "backend": getattr(backend, "type_value", None),
        "score_type": getattr(score_type, "value", score_type),
    }
