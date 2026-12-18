"""Schemas for Explorer API (generate outputs, evaluate, etc.)."""

import uuid
from functools import cached_property
from typing import Any, Dict, List, Optional

from pydantic import UUID4, BaseModel, ConfigDict, Field, computed_field

from rhesis.backend.app.models.topic import TOPIC_SEPARATOR, topic_levels
from rhesis.backend.app.schemas import Base
from rhesis.backend.app.schemas.base import BulkIds
from rhesis.backend.app.schemas.explorer_metadata import ExplorerLabel, ExplorerMetricEvalDetail
from rhesis.backend.app.schemas.test_set import TestSet as TestSetSchema

# ---------------------------------------------------------------------------
# Tree nodes — the response contract for the /explorer tree endpoints
# ---------------------------------------------------------------------------


class TestTreeNode(BaseModel):
    """A single node in an Explorer test tree — either a test or a topic marker."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    topic: str = ""
    input: str = ""
    output: str = ""
    # The effective label: a person's annotation where there is one, otherwise the
    # metric's own verdict from the metadata. "error" is written by the evaluation
    # path when a metric raises. ``labeler`` says which of the two this is.
    label: ExplorerLabel = ""
    labeler: str = ""
    to_eval: bool = True
    model_score: float = 0.0
    metrics: Optional[Dict[str, ExplorerMetricEvalDetail]] = None
    # How many people have labelled this test, and the newest of those labels.
    # Both absent for a node nobody has annotated, so the tree can show the
    # indicator without a second request.
    annotations_count: int = 0
    last_annotation: Optional[Dict[str, Any]] = None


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


class CreateExplorerTestBody(BaseModel):
    """JSON body for POST /explorer/{{id}}/tests.

    Single model avoids FastAPI multi-``Body()`` parsing edge cases with the
    client JSON (fields being dropped or misread).
    """

    model_config = ConfigDict(extra="ignore")

    topic: Optional[str] = None
    input: str = Field(..., description="Test input / prompt text")
    output: str = Field(default="", description="Expected or actual output")
    labeler: str = Field(default="user", description="Who labelled this test")
    label: Optional[str] = Field(
        default=None,
        description="Label: 'pass', 'fail', or empty",
    )
    model_score: float = Field(default=0.0, description="Model score")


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
