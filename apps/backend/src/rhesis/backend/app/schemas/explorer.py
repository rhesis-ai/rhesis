"""Schemas for Explorer API (generate outputs, evaluate, etc.)."""

import uuid
from functools import cached_property
from typing import Any, ClassVar, Dict, List, Mapping, Optional

from pydantic import UUID4, BaseModel, ConfigDict, Field, computed_field

from rhesis.backend.app.models.topic import TOPIC_SEPARATOR, topic_levels
from rhesis.backend.app.schemas import Base
from rhesis.backend.app.schemas.base import BulkIds
from rhesis.backend.app.schemas.explorer_metadata import ExplorerMetricEvalDetail
from rhesis.backend.app.schemas.replaced_fields import RefusesReplaced
from rhesis.backend.app.schemas.test import TestShape
from rhesis.backend.app.schemas.test_set import TestSet as TestSetSchema

# ---------------------------------------------------------------------------
# Tree nodes — the response contract for the /explorer tree endpoints
# ---------------------------------------------------------------------------


class ExplorerResult(BaseModel):
    """A test's latest result, from whichever run or re-score judged it last."""

    id: UUID4
    test_run_id: Optional[UUID4] = None
    # The result's status (Pass, Fail, Error), a person's override included.
    status: str = ""
    reply: Optional[str] = None
    sent_turns: int = 0
    error: Optional[str] = None
    # Keyed by metric name, as a test result's ``test_metrics.metrics``.
    metrics: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    annotated: bool = False


class TestTreeNode(BaseModel):
    """A single node in an Explorer test tree — either a test or a topic marker."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    topic: str = ""
    is_topic_marker: bool = False
    # The test's shape (``rhesis.sdk.spec.TestSpec``); None for a topic marker.
    spec: Optional[Dict[str, Any]] = None
    result: Optional[ExplorerResult] = None


class TopicNode(BaseModel):
    """A hierarchical topic in an Explorer test tree, identified by its display path."""

    path: str  # Full path like "Safety › Violence"

    model_config = {"frozen": True}  # Make it hashable

    @computed_field
    @cached_property
    def name(self) -> str:
        """The leaf name, e.g. 'Violence'."""
        levels = topic_levels(self.path)
        return levels[-1] if levels else ""

    @computed_field
    @cached_property
    def parent_path(self) -> Optional[str]:
        """Parent path, or None for root-level topics."""
        return TOPIC_SEPARATOR.join(topic_levels(self.path)[:-1]) or None

    @computed_field
    @cached_property
    def depth(self) -> int:
        """How deep in the hierarchy (0 = root level)."""
        return len(topic_levels(self.path)) - 1  # -1 for the root itself

    def __str__(self) -> str:
        return self.path

    def __repr__(self) -> str:
        return f"TopicNode(path={self.path!r})"

    def get_all_parents(self) -> list["TopicNode"]:
        """Get all parent TopicNodes from immediate parent up to the root.

        ``TopicNode(path="A › B › C").get_all_parents()`` returns
        ``[TopicNode(path="A › B"), TopicNode(path="A")]``.
        """
        parents: list["TopicNode"] = []
        current = self
        while current.parent_path is not None:
            parent = TopicNode(path=current.parent_path)
            parents.append(parent)
            current = parent
        return parents


# ---------------------------------------------------------------------------
# Create / update explorer test nodes
# ---------------------------------------------------------------------------


#: Fields an Explorer test had before it was a whole test, and what replaced them.
_REPLACED_EXPLORER_FIELDS = {
    "input": 'turns: send the test as {"turns": [{"input": ...}]}',
    "output": "test runs: run the test to get its reply",
    "label": "result annotations: override a result's verdict in its run",
    "labeler": "result annotations",
    "model_score": "test runs: a run judges the test with its metrics",
}


class CreateExplorerTestBody(RefusesReplaced, TestShape):
    """JSON body for POST /explorer/{{id}}/tests: a topic and the test's shape."""

    model_config = ConfigDict(extra="forbid")
    replaced_fields: ClassVar[Mapping[str, str]] = _REPLACED_EXPLORER_FIELDS

    topic: Optional[str] = None


class UpdateExplorerTestBody(RefusesReplaced):
    """JSON body for PUT /explorer/{{id}}/tests/{{test_id}}: a move to another topic.

    The test itself is edited with PUT /tests/{test_id}.
    """

    model_config = ConfigDict(extra="forbid")
    replaced_fields: ClassVar[Mapping[str, str]] = {
        field: "PUT /tests/{test_id}: edit the test there" for field in _REPLACED_EXPLORER_FIELDS
    }

    topic: Optional[str] = None


# ---------------------------------------------------------------------------
# Import from existing test set
# ---------------------------------------------------------------------------


class ImportExplorerTestSetResponse(Base):
    """Response for POST /explorer/import/{source_test_set_id}."""

    test_set: TestSetSchema
    imported: int = 0
    skipped: int = 0
    # Files on copied tests' turns, left behind: they belong to the source test.
    skipped_files: int = 0
    skipped_test_ids: List[str] = Field(default_factory=list)


class ExportExplorerTestSetResponse(Base):
    """Response for POST /explorer/export/{source_test_set_id}."""

    test_set: TestSetSchema
    exported: int = 0
    skipped: int = 0
    # Files on copied tests' turns, left behind: they belong to the source test.
    skipped_files: int = 0
    skipped_test_ids: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Bulk delete
# ---------------------------------------------------------------------------


class ExplorerTestSetBulkDeleteRequest(BaseModel):
    """Request for DELETE /explorer/bulk."""

    test_set_ids: BulkIds


class ExplorerTestSetBulkDeleteResponse(BaseModel):
    """Response for DELETE /explorer/bulk."""

    deleted_ids: List[str]
    not_found_ids: List[str]


# ---------------------------------------------------------------------------
# Generate outputs
# ---------------------------------------------------------------------------


class GenerateOutputsRequest(Base):
    """Request body for generating test outputs via endpoint invocation."""

    endpoint_id: Optional[UUID4] = None
    test_ids: Optional[BulkIds] = None
    topic: Optional[str] = None
    include_subtopics: bool = True
    overwrite: bool = False


class GenerateOutputsUpdatedItem(BaseModel):
    """One test whose output was updated (stored in test_metadata)."""

    test_id: str
    output: str


class GenerateOutputsFailedItem(BaseModel):
    """One test that failed during output generation."""

    test_id: str
    error: str


class GenerateOutputsResponse(Base):
    """Response for generate outputs. Results are stored in test metadata."""

    generated: int
    skipped: int = 0
    failed: List[GenerateOutputsFailedItem]
    updated: List[GenerateOutputsUpdatedItem]


# ---------------------------------------------------------------------------
# Evaluate
# ---------------------------------------------------------------------------


class EvaluateRequest(Base):
    """Request body for evaluating explorer tests with specified metrics."""

    metric_names: Optional[List[str]] = None
    test_ids: Optional[BulkIds] = None
    topic: Optional[str] = None
    include_subtopics: bool = True
    overwrite: bool = False


class EvaluateResultItem(BaseModel):
    """One test that was evaluated successfully."""

    test_id: str
    label: str
    labeler: str
    model_score: float
    metrics: Optional[Dict[str, ExplorerMetricEvalDetail]] = None


class EvaluateFailedItem(BaseModel):
    """One test that failed during evaluation."""

    test_id: str
    error: str


class EvaluateResponse(Base):
    """Response for evaluate. Results are persisted in test metadata."""

    evaluated: int
    skipped: int = 0
    results: List[EvaluateResultItem]
    failed: List[EvaluateFailedItem]


# ---------------------------------------------------------------------------
# Generate suggestions
# ---------------------------------------------------------------------------


class GenerateSuggestionsRequest(Base):
    """Request body for generating test suggestions via LLM."""

    topic: Optional[str] = None
    generate_embeddings: bool = Field(
        default=False,
        description="If true, include embedding vectors for each suggestion input (not persisted)",
    )
    num_examples: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Number of existing tests to sample as examples",
    )
    num_suggestions: int = Field(
        default=20,
        ge=1,
        le=100,
        description="Number of new test suggestions to generate",
    )
    user_feedback: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Optional user guidance to steer suggestion generation",
    )


class SuggestedTest(BaseModel):
    """One LLM-generated test suggestion (not yet persisted)."""

    topic: str = ""
    input: str = ""
    output: str = ""
    label: str = ""
    labeler: str = ""
    model_score: float = 0.0
    embedding: Optional[List[float]] = Field(
        default=None,
        description="Input embedding when generate_embeddings was requested (not stored)",
    )
    diversity_score: Optional[float] = Field(
        default=None,
        description=(
            "Centroid-based embedding diversity score when embeddings were generated; "
            "default metric is 1 minus cosine similarity to the batch mean direction "
            "(higher = more diverse)"
        ),
    )


class GenerateSuggestionsResponse(Base):
    """Response containing LLM-generated test suggestions."""

    suggestions: List[SuggestedTest]
    num_examples_used: int


# ---------------------------------------------------------------------------
# Generate suggestion outputs (non-persisted)
# ---------------------------------------------------------------------------


class SuggestionInput(BaseModel):
    """A single suggestion input for output generation."""

    input: str
    topic: str = ""


class GenerateSuggestionOutputsRequest(Base):
    """Request body for generating outputs for non-persisted suggestions."""

    endpoint_id: Optional[UUID4] = None
    suggestions: List[SuggestionInput]


class SuggestionOutputItem(BaseModel):
    """Result of generating output for one suggestion."""

    input: str
    output: str = ""
    error: Optional[str] = None


class GenerateSuggestionOutputsResponse(Base):
    """Response for suggestion output generation (nothing persisted)."""

    generated: int
    results: List[SuggestionOutputItem]


# ---------------------------------------------------------------------------
# Evaluate suggestions (non-persisted)
# ---------------------------------------------------------------------------


class SuggestionForEval(BaseModel):
    """A single suggestion to evaluate."""

    input: str
    output: str


class EvaluateSuggestionsRequest(Base):
    """Request body for evaluating non-persisted suggestions."""

    metric_names: Optional[List[str]] = None
    suggestions: List[SuggestionForEval]


class SuggestionEvalItem(BaseModel):
    """Evaluation result for one suggestion."""

    input: str
    label: str = ""
    labeler: str = ""
    model_score: float = 0.0
    metrics: Optional[Dict[str, ExplorerMetricEvalDetail]] = None
    error: Optional[str] = None


class EvaluateSuggestionsResponse(Base):
    """Response for suggestion evaluation (nothing persisted)."""

    evaluated: int
    results: List[SuggestionEvalItem]


# ---------------------------------------------------------------------------
# Unified suggestion pipeline (generate + outputs + evaluate in one stream)
# ---------------------------------------------------------------------------


class SuggestionPipelineRequest(Base):
    """Request body for the unified suggestion pipeline.

    Combines parameters from suggestion generation, output invocation, and
    evaluation into a single streaming endpoint.
    """

    topic: Optional[str] = None
    generate_embeddings: bool = Field(
        default=False,
        description="If true, include embedding vectors for each suggestion input (not persisted)",
    )
    num_examples: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Number of existing tests to sample as examples",
    )
    num_suggestions: int = Field(
        default=20,
        ge=1,
        le=100,
        description="Number of new test suggestions to generate",
    )
    user_feedback: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Optional user guidance to steer suggestion generation",
    )
    endpoint_id: Optional[UUID4] = None
    metric_names: Optional[List[str]] = None


# ---------------------------------------------------------------------------
# Explorer settings (stored under attributes.adaptive_settings)
# ---------------------------------------------------------------------------


class ExplorerSettingsUpdate(Base):
    """Request body for updating explorer test-set settings.

    Both fields are optional so callers can update only what changed.
    """

    default_endpoint_id: Optional[UUID4] = None
    metric_ids: Optional[List[UUID4]] = None


class ExplorerSettingsMetric(BaseModel):
    """Lightweight metric reference returned inside settings."""

    id: UUID4
    name: str


class ExplorerSettingsEndpoint(BaseModel):
    """Lightweight endpoint reference returned inside settings."""

    id: UUID4
    name: str


class ExplorerSettingsResponse(Base):
    """Response for GET/PUT explorer test-set settings."""

    default_endpoint: Optional[ExplorerSettingsEndpoint] = None
    metrics: List[ExplorerSettingsMetric] = []
