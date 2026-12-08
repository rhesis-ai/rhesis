from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from pydantic import UUID4, BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from rhesis.backend.app.constants import ExecutionMode, TestType
from rhesis.backend.app.models.enums import TestOrigin
from rhesis.backend.app.schemas.base import Base, BulkIds, ServerIdentity
from rhesis.backend.app.schemas.references import StatusReference
from rhesis.backend.app.schemas.tag import Tag, TagRead
from rhesis.backend.app.schemas.test import TestShape
from rhesis.backend.app.schemas.topic import TopicPath
from rhesis.backend.app.schemas.user import UserReference


class TagMatch(str, Enum):
    """Whether a test needs any of the chosen tags, or every one of them."""

    ANY = "any"
    ALL = "all"


class MetricsSource(str, Enum):
    """Enum for tracking the source of metrics used in a test execution."""

    REQUIREMENT = "requirement"
    TEST_SET = "test_set"
    EXECUTION_TIME = "execution_time"


# TestSet schemas
class TestSetBase(Base):
    name: str
    description: Optional[str] = None
    short_description: Optional[str] = None
    slug: Optional[str] = None
    status_id: Optional[UUID4] = None
    tags: Optional[List[Tag]] = []
    attributes: Optional[dict] = None
    user_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None
    priority: Optional[int] = 0
    organization_id: Optional[UUID4] = None


class TestSetCreate(TestSetBase):
    pass


class ExplorerTestSetCreate(Base):
    """Request body for creating a test set for Explorer (test tree)."""

    name: str
    description: Optional[str] = None


class TestSetUpdate(TestSetBase):
    name: str = None


class TestSet(TestSetBase, ServerIdentity):
    id: UUID4
    created_at: Union[datetime, str]
    updated_at: Union[datetime, str]
    # Response-only (not on TestSetBase) -- a client-settable flag would let anyone
    # forge an Explorer set.
    explorer_row: bool = False
    # Response-only for the same reason: a client-settable metric_id would let
    # anyone hide a test set from the list, or unhide a metric's tuning set.
    metric_id: Optional[UUID4] = None

    model_config = ConfigDict(from_attributes=True)


# The detailed model with expanded relations. status is kept despite the exclusions
# below: it's referenced today only as an OData filter path ('status.name'), so its
# consumption is unclear rather than confirmed-unused.
class TestSetDetail(TestSet):
    name: Optional[str] = None
    tags: Optional[List[TagRead]] = None
    attributes: Optional[Dict[str, Any]] = None
    counts: Optional[Dict[str, Any]] = None

    status: Optional[StatusReference] = None
    user: Optional[UserReference] = None


# Bulk creation models
class TestPrompt(BaseModel):
    content: str
    language_code: str = "en"
    expected_response: Optional[str] = None


class TestData(TestShape):
    prompt: Optional[TestPrompt] = None  # Optional for Multi-Turn tests
    # Blank links none. A category sent apart becomes the topic path's first level.
    requirement: Optional[str] = None
    category: SkipJsonSchema[Optional[str]] = None
    topic: Optional[TopicPath] = None
    # Typed as the enum so the two legal values appear in the OpenAPI schema.
    # The before-validator keeps accepting loose casing from existing clients.
    test_type: Optional[TestType] = None
    test_configuration: Optional[Dict[str, Any]] = None
    test_parameters: Optional[Dict[str, Any]] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    origin: Optional[TestOrigin] = None
    language_code: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = {}

    @field_validator("test_type", mode="before")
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


class TestSetBulkCreate(BaseModel):
    name: str
    description: Optional[str] = None
    short_description: Optional[str] = None
    owner_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None
    priority: Optional[int] = None
    project_id: Optional[UUID4] = None
    tests: List[TestData]
    metadata: Optional[Dict[str, Any]] = None

    @field_validator("owner_id", "assignee_id")
    @classmethod
    def validate_uuid_fields(cls, v):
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


class TestSetBulkResponse(BaseModel):
    id: UUID4
    name: str
    description: Optional[str] = None
    short_description: Optional[str] = None
    status_id: Optional[UUID4] = None
    user_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    attributes: Optional[Dict[str, Any]] = None
    # How many tests the set actually ended up with, which is not always how
    # many were sent. The MCP count_check on create_test_set_bulk reads this
    # field by name, so an agent reporting the request instead of the result
    # is contradicted by the response (issue #2516). Set by the router.
    total_tests: int = 0

    model_config = ConfigDict(from_attributes=True)


class TestSetBulkAssociateRequest(BaseModel):
    test_ids: BulkIds


class TestSetTestTag(BaseModel):
    """A tag used on a test set's tests, and how many of them carry it."""

    name: str
    test_count: int


class TestSetBulkAssociateResponse(BaseModel):
    success: bool
    total_tests: int
    message: str
    metadata: Dict[str, Any] = {
        "new_associations": None,
        "existing_associations": None,
        "invalid_associations": None,
        "existing_test_ids": None,
        "invalid_test_ids": None,
    }

    model_config = ConfigDict(from_attributes=True)


class TestSetBulkDisassociateRequest(BaseModel):
    test_ids: BulkIds


class TestSetBulkDisassociateResponse(BaseModel):
    success: bool
    total_tests: int
    removed_associations: int
    message: str


class TestSetBulkDeleteRequest(BaseModel):
    test_set_ids: BulkIds


class TestSetBulkDeleteResponse(BaseModel):
    deleted_ids: List[str]
    not_found_ids: List[str]


class ExecutionMetric(BaseModel):
    """Metric specification for execution-time metric override.

    When specified at execution time, these metrics completely override
    test set metrics and requirement metrics.
    """

    id: UUID4
    name: str
    target: Optional[Union[str, Dict[str, Any]]] = Field(
        default=None,
        description=(
            "What the metric judges in this run only, in place of its saved target: a "
            'preset such as "retrieval", or a target object.'
        ),
    )


#: How many tags a run can filter its tests by.
MAX_TESTS_TAGGED = 20


class TestSetExecutionRequest(BaseModel):
    """Request model for test set execution with flexible execution options."""

    # `validate_default` so an omitted field is filled in too. Without it the
    # validator below only ran when a caller sent the key, and a request that
    # left it out recorded no mode at all. The run still went parallel, and the
    # Configuration tab, with nothing to read, said "Default" instead of naming
    # the mode it ran in.
    execution_options: Optional[Dict[str, Any]] = Field(default=None, validate_default=True)
    metrics: Optional[List[ExecutionMetric]] = None
    execution_model_id: Optional[UUID4] = None
    evaluation_model_id: Optional[UUID4] = None
    experiment_id: Optional[UUID4] = Field(
        default=None,
        description=(
            "When set (optionally with version / environment), intent is stored on the "
            "created test configuration and resolved into a run snapshot at queue "
            "time. Omit experiment_id, version, and environment for legacy executions."
        ),
    )
    version: Optional[str] = None
    environment: Optional[str] = None
    tests_tagged_match: TagMatch = Field(
        TagMatch.ANY,
        description=(
            "Whether a test needs any of tests_tagged or all of them. Ignored when "
            "tests_tagged is empty."
        ),
    )
    tests_tagged: List[str] = Field(
        default_factory=list,
        max_length=MAX_TESTS_TAGGED,
        description="Run only the tests carrying any of these tags. Empty runs every test.",
    )

    @model_validator(mode="before")
    @classmethod
    def _no_reused_outputs(cls, data: Any) -> Any:
        # Older clients re-scored through here; ignoring the field would call the endpoint.
        if isinstance(data, dict) and data.get("reference_test_run_id"):
            raise ValueError(
                "reference_test_run_id is gone: re-score a run with POST "
                "/test_runs/{test_run_id}/rescore"
            )
        return data

    @field_validator("tests_tagged")
    @classmethod
    def clean_tests_tagged(cls, v: List[str]) -> List[str]:
        return list(dict.fromkeys(tag.strip() for tag in v if tag.strip()))

    @field_validator("execution_options")
    @classmethod
    def validate_execution_options(cls, v):
        default = ExecutionMode.PARALLEL.value
        if v is None:
            return {"execution_mode": default}
        if v.get("execution_mode") is None:
            # Named, not left out, so what ran is on the record and readers do not
            # have to know which mode the worker falls back to.
            v["execution_mode"] = default
            return v
        try:
            v["execution_mode"] = ExecutionMode(v["execution_mode"]).value
        except ValueError:
            allowed = ", ".join(f'"{mode.value}"' for mode in ExecutionMode)
            raise ValueError(f"execution_mode must be one of {allowed}") from None
        return v


class TestRunRescoreRequest(BaseModel):
    """Re-score a test run: judge its traces again, without calling the endpoint."""

    metrics: Optional[List[ExecutionMetric]] = Field(
        default=None, description="The metrics to judge with; every scope's when left out"
    )
    evaluation_model_id: Optional[UUID4] = None
