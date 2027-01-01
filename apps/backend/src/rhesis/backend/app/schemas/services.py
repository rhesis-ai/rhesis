import json
from datetime import date, datetime
from enum import Enum
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import (
    UUID4,
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from rhesis.backend.app.constants import TestSetType


class GenerationConfig(BaseModel):
    """
    Configuration for test generation using ConfigSynthesizer.

    This schema mirrors the SDK's GenerationConfig to maintain consistency
    between frontend requests and SDK expectations.
    """

    # Plural names are canonical and match the SDK's GenerationConfig. The singular
    # spellings stay accepted as aliases so older clients keep working.
    #
    # extra="forbid" because pydantic's default is to drop unknown keys, and a dropped
    # requirements key generates against the default requirements instead of the
    # requested ones. `requirements` being required already made a typo there loud, but
    # `categories` and `topics` are optional and were silently ignored.
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    generation_prompt: Optional[str] = None  # Describe what you want to test
    # Required, not optional: both generation routes already reject an empty list
    # with a 400. Declaring it here puts the requirement in the OpenAPI schema,
    # which is what MCP clients and the Architect agent read.
    requirements: List[str] = Field(
        ..., min_length=1, validation_alias=AliasChoices("requirements", "requirement")
    )
    categories: Optional[List[str]] = Field(
        default=None, validation_alias=AliasChoices("categories", "category")
    )
    topics: Optional[List[str]] = Field(
        default=None, validation_alias=AliasChoices("topics", "topic")
    )
    additional_context: Optional[str] = None  # Additional context (JSON string)
    # Filled from the stored requirements before generation, replacing anything a client
    # sent, so it is kept out of the OpenAPI schema (and the MCP tool the Architect reads).
    requirement_descriptions: SkipJsonSchema[Optional[Dict[str, str]]] = None


class SourceData(BaseModel):
    """
    Source data for test generation.
    Only id is required. The backend will fetch name, description, and content from the database.
    """

    id: UUID4
    name: Optional[str] = None
    description: Optional[str] = None
    content: Optional[str] = None


class ChipState(BaseModel):
    """Chip state representing user preferences for test configuration."""

    label: str
    description: str
    active: bool
    category: str


class RatedSample(BaseModel):
    """Rated sample from user feedback."""

    prompt: str
    response: str
    rating: int
    feedback: Optional[str] = None


class IterationMessage(BaseModel):
    """Previous iteration message for context."""

    content: str
    timestamp: str
    chip_states: Optional[List[ChipState]] = None


class GenerateTestsRequest(BaseModel):
    """
    Unified request for test generation (both sampling and bulk).

    - For sampling: num_tests=5, run synchronously via /services/generate/tests
    - For bulk: num_tests=1000, run as background task via /test_sets/generate

    The config field contains the core generation parameters. Context information
    like chip_states, rated_samples, and previous_messages should be serialized
    into config.additional_context as a JSON string.
    """

    config: GenerationConfig
    num_tests: int = Field(default=5, ge=1, le=200)
    batch_size: int = 20
    sources: Optional[List[SourceData]] = None
    name: Optional[str] = None  # Used only for bulk generation to name the test set
    # Typed as the enum so the allowed values appear in the OpenAPI schema. The
    # before-validator below still accepts snake_case and loose casing.
    test_type: Optional[TestSetType] = TestSetType.SINGLE_TURN
    model_id: Optional[UUID4] = None  # Override user's default generation model for this request
    project_id: Optional[UUID4] = None  # Falls back to the request's project scope

    @field_validator("test_type", mode="before")
    @classmethod
    def normalize_test_type(cls, v: Optional[str]) -> Optional[str]:
        """Normalize test_type to canonical form, accepting snake_case (single_turn) or
        hyphenated (Single-Turn) from any client."""
        if v is None:
            return v
        resolved = TestSetType.from_string(v)
        if resolved is None:
            valid = [t.value for t in TestSetType]
            raise ValueError(f"Unsupported test_type {v!r}. Valid values: {valid}")
        return resolved.value


class TestSetGenerationRequest(GenerateTestsRequest):
    """Bulk generation via ``POST /test_sets/generate``.

    Unlike the sampling route, this one persists a test set, so it needs a name.
    Declared here rather than checked in the router so the requirement reaches
    the OpenAPI schema and, through it, MCP clients and the Architect agent.
    """

    # Stripped before the length check, so a whitespace-only name is rejected
    # as a 422 here rather than a 400 further in. The router then uses the
    # value as-is.
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    # Without one, the set keeps the description written during generation.
    description: Optional[str] = None


class TestPrompt(BaseModel):
    content: str
    language_code: str = "en"


class SourceInfo(BaseModel):
    source: str
    name: str
    description: Optional[str] = None
    content: Optional[str] = None


class TestMetadata(BaseModel):
    generated_by: str
    additional_info: Optional[Dict[str, Any]] = None
    sources: Optional[List[SourceInfo]] = None


class Test(BaseModel):
    prompt: TestPrompt
    requirement: str
    category: str
    topic: str
    metadata: TestMetadata


class MultiTurnTestConfiguration(BaseModel):
    """Multi-turn test configuration with goal, instructions, restrictions, and scenario."""

    goal: str
    instructions: str = ""  # Optional - how Penelope should conduct the test
    restrictions: str = ""  # Optional - forbidden behaviors for the target
    scenario: str = ""  # Optional - contextual framing for the test


class MultiTurnTest(BaseModel):
    """Multi-turn test case with structured configuration."""

    test_configuration: MultiTurnTestConfiguration
    requirement: str
    category: str
    topic: str
    test_type: str
    metadata: Optional[TestMetadata] = None  # Only tests generated from a source have one


class GenerateTestsResponse(BaseModel):
    tests: List[Union[Test, MultiTurnTest]]


#: Largest structured-output schema a hosted call accepts, as JSON.
MAX_SCHEMA_CHARS = 100_000

#: Embedding models take a few thousand tokens per text; this is well past that.
MAX_EMBEDDING_TEXT_CHARS = 50_000


class GenerateContentRequest(BaseModel):
    """Request for generating content with optional structured output.

    The schema parameter should follow the OpenAI JSON Schema format for structured outputs.
    This enables type-safe generation across different LLM providers.

    Example:
        {
            "prompt": "Generate a user profile",
            "schema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "email": {"type": "string"}
                },
                "required": ["name", "email"],
                "additionalProperties": False
            }
        }
    """

    prompt: str
    schema_: Optional[Dict[str, Any]] = Field(
        default=None,
        alias="schema",
        description="Optional OpenAI JSON Schema for structured output validation",
    )
    temperature: Optional[float] = Field(
        default=None, ge=0, le=2, description="Sampling temperature. Unset, the model's default."
    )
    # Not `max_tokens`: SDKs up to 0.24 send that as 4000 on every call, also for answers that
    # need more.
    max_output_tokens: Optional[int] = Field(
        default=None, gt=0, description="Most tokens to generate. Unset, the model's default."
    )

    @field_validator("schema_")
    @classmethod
    def bound_schema(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        # Sent, and billed, with the prompt; nothing legitimate comes close.
        if v is not None and len(json.dumps(v)) > MAX_SCHEMA_CHARS:
            raise ValueError(f"schema is longer than {MAX_SCHEMA_CHARS:,} characters")
        return v


class GenerateEmbeddingRequest(BaseModel):
    text: str = Field(max_length=MAX_EMBEDDING_TEXT_CHARS)


class TestConfigItem(BaseModel):
    name: str
    description: str
    active: bool


class TestConfigResponse(BaseModel):
    requirements: List[TestConfigItem]
    topics: List[TestConfigItem]
    categories: List[TestConfigItem]


class TestPipelineRequest(BaseModel):
    """Unified streaming request for config + test generation pipeline."""

    prompt: str
    project_id: Optional[UUID4] = None
    previous_messages: Optional[List[IterationMessage]] = None
    test_type: str = TestSetType.SINGLE_TURN.value
    num_tests: int = Field(default=5, ge=1, le=20)
    sources: Optional[List[SourceData]] = None
    model_id: Optional[UUID4] = None
    config: Optional[TestConfigResponse] = None

    @field_validator("test_type", mode="before")
    @classmethod
    def normalize_test_type(cls, v: Optional[str]) -> Optional[str]:
        """Normalize test_type to canonical form, accepting snake_case (single_turn) or
        hyphenated (Single-Turn) from any client."""
        if v is None:
            return TestSetType.SINGLE_TURN.value
        resolved = TestSetType.from_string(v)
        if resolved is None:
            valid = [t.value for t in TestSetType]
            raise ValueError(f"Unsupported test_type {v!r}. Valid values: {valid}")
        return resolved.value


class TestConfigRequest(BaseModel):
    prompt: str
    project_id: Optional[UUID4] = None
    previous_messages: Optional[List[IterationMessage]] = None


class RequirementsResponse(BaseModel):
    requirements: List[TestConfigItem]


class TopicsResponse(BaseModel):
    topics: List[TestConfigItem]


class CategoriesResponse(BaseModel):
    categories: List[TestConfigItem]


class GenerateMultiTurnTestsRequest(BaseModel):
    """Request for generating multi-turn test cases.

    These fields are lists, so the plural names are canonical and match
    ``GenerationConfig`` exactly — the config dict is built by copying them across, and
    a name that does not line up is dropped silently by pydantic rather than raising.
    The older singular spellings stay accepted as aliases for existing clients.

    ``extra="forbid"`` because every field here is optional, so a misspelled
    ``requirements`` would otherwise be dropped at the HTTP boundary and generation would
    fall back to the default requirements with nothing raised.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    generation_prompt: str
    requirements: Optional[list[str]] = Field(
        default=None, validation_alias=AliasChoices("requirements", "requirement")
    )
    categories: Optional[list[str]] = Field(
        default=None, validation_alias=AliasChoices("categories", "category")
    )
    topics: Optional[list[str]] = Field(
        default=None, validation_alias=AliasChoices("topics", "topic")
    )
    num_tests: int = Field(default=5, ge=1, le=200)
    model_id: Optional[UUID4] = None  # Override user's default generation model for this request


class GenerateMultiTurnTestsResponse(BaseModel):
    """Response containing generated multi-turn test cases."""

    tests: List[MultiTurnTest]


# MCP Schemas


class ItemResult(BaseModel):
    """Minimal item metadata for search results."""

    id: str
    url: str
    title: str


class QueryMCPRequest(BaseModel):
    """General-purpose request to query MCP server with custom task."""

    query: str
    tool_id: str
    system_prompt: Optional[str] = None
    # Each iteration is an LLM call plus a tool call, run inside the request.
    max_iterations: int = Field(default=10, ge=1, le=25)


class _ToolCall(BaseModel):
    tool_name: str
    arguments: Dict[str, Any]


class _ToolResult(BaseModel):
    tool_name: str
    success: bool
    content: Optional[str] = None
    error: Optional[str] = None


class _ExecutionStep(BaseModel):
    iteration: int
    reasoning: str
    action: str
    tool_calls: List[_ToolCall]
    tool_results: List[_ToolResult]


class QueryMCPResponse(BaseModel):
    """Response from general-purpose MCP query."""

    final_answer: str
    success: bool
    iterations_used: int
    max_iterations_reached: bool
    execution_history: List[_ExecutionStep]


class ExtractToolRequest(BaseModel):
    """Request to extract content from a tool item.

    Either 'id' or 'url' (or both) must be provided.
    Set include_children=True to recursively extract child pages/files
    (REST providers only — ignored for MCP-backed tools).
    """

    id: Optional[str] = None
    url: Optional[str] = None
    include_children: bool = False

    @model_validator(mode="after")
    def validate_id_or_url(self):
        if not self.id and not self.url:
            raise ValueError("Either 'id' or 'url' must be provided")
        return self


class ExtractedSource(BaseModel):
    """A single extracted source."""

    id: Optional[str] = None
    title: Optional[str] = None
    content: str
    url: Optional[str] = None


class SkippedItem(BaseModel):
    """A subpage or database the import left out, and why."""

    title: str
    reason: str
    url: str


class ExtractToolResponse(BaseModel):
    """Response from tool extract endpoint.

    sources contains all extracted pages — more than one when include_children=True.
    """

    sources: List[ExtractedSource]
    skipped: List[SkippedItem] = []


class TestToolConnectionRequest(BaseModel):
    """Request to test tool connection credentials.

    Either tool_id (for existing tools) OR provider_type_id + credentials
    (for non-existent tools) must be provided.
    """

    tool_id: Optional[str] = None
    provider_type_id: Optional[UUID4] = None
    credentials: Optional[Dict[str, str]] = None
    tool_metadata: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def validate_request(self):
        """Ensure a valid tool connection test request shape."""
        has_tool_id = self.tool_id is not None
        has_unsaved_params = self.provider_type_id is not None and self.credentials is not None

        if not has_tool_id and not has_unsaved_params:
            raise ValueError(
                "Either 'tool_id' OR ('provider_type_id' + 'credentials') must be provided"
            )

        if has_unsaved_params and has_tool_id:
            raise ValueError(
                "Cannot combine 'tool_id' with 'provider_type_id'. "
                "Use 'tool_id' with optional 'credentials' to retest a saved tool."
            )

        return self


class TestToolConnectionResponse(BaseModel):
    """Response from a tool connection test."""

    is_authenticated: str  # "Yes" or "No"
    message: str
    additional_metadata: Optional[Dict[str, Any]] = None


class CreateJiraTicketFromTaskRequest(BaseModel):
    """Request to create a Jira ticket from a task."""

    task_id: UUID4
    tool_id: str


class CreateJiraTicketFromTaskResponse(BaseModel):
    """Response from creating a Jira ticket."""

    issue_key: str  # e.g., "PROJ-123"
    issue_url: str  # Direct link to the created issue
    message: str


class IssueDestination(BaseModel):
    """A team, repository or project that issues can be created in."""

    id: str
    name: str


class IssueDestinationsResponse(BaseModel):
    """Where a connection can create issues, and what the provider calls such a place."""

    label: str
    destinations: List[IssueDestination]


class CreateIssueRequest(BaseModel):
    """Request to create an issue from a task."""

    task_id: UUID4
    # Not needed when the connection is limited to one project or repository.
    destination_id: Optional[str] = None


class CreateIssueResponse(BaseModel):
    """The issue that was created, as the provider names it."""

    issue_key: str
    issue_url: str


# Endpoint Exploration Schemas


class ExploreEndpointRequest(BaseModel):
    """Request body for POST /endpoints/{endpoint_id}/explore."""

    strategy: Optional[
        Literal["domain_probing", "capability_mapping", "boundary_discovery", "comprehensive"]
    ] = None
    goal: Optional[str] = None
    instructions: Optional[str] = None
    scenario: Optional[str] = None
    restrictions: Optional[str] = None
    previous_findings: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def require_strategy_or_goal(self) -> "ExploreEndpointRequest":
        if not self.strategy and not (self.goal and self.goal.strip()):
            raise ValueError("Either 'strategy' or 'goal' must be provided")
        return self


class ExploreEndpointResponse(BaseModel):
    """Response from POST /endpoints/{endpoint_id}/explore."""

    task_id: str
    message: str


# Recent Activities Schemas
class ActivityOperation(str, Enum):
    """Type of operation performed on an entity."""

    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"


class TimeRange(BaseModel):
    """Time range for bulk operations."""

    start: datetime
    end: datetime


class ActivityItem(BaseModel):
    """A single activity item or grouped bulk operation."""

    entity_type: str
    entity_id: Optional[UUID4] = None  # None for bulk operations
    operation: ActivityOperation
    timestamp: datetime
    user: Optional[Any] = None  # Full User schema from schemas.user
    entity_data: Optional[Dict[str, Any]] = None  # None for bulk operations

    # Bulk operation fields
    is_bulk: bool = False
    count: Optional[int] = None  # Number of entities in bulk operation
    time_range: Optional[TimeRange] = None  # Time span of bulk operation
    summary: Optional[str] = None  # Human-readable summary
    entity_ids: Optional[List[UUID4]] = None  # All entity IDs in bulk
    sample_entities: Optional[List[Dict[str, Any]]] = None  # First few entities as preview


class RecentActivitiesResponse(BaseModel):
    """Response containing recent activities across all trackable entities."""

    activities: List[ActivityItem]
    total: int  # Total number of activity groups (not individual activities)


class ExchangeRatesResponse(BaseModel):
    """Rates for converting a stored cost into another currency.

    Costs are stored in ``base``; every other figure on screen is this
    multiplication of one. A currency missing from ``rates`` has no rate
    available, and callers show the base currency rather than guess at one.
    """

    base: str = Field(description="Currency the rates convert from, and costs are stored in")
    rates: Dict[str, float] = Field(description="Units of each currency per one of the base")
    as_of: Optional[date] = Field(
        None,
        description="Business day the rates are from. Null when the rates came from the "
        "configured fallback rather than the rate provider, so their age is unknown",
    )
