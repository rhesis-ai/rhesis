"""Requests and responses for starting a batch of test runs at once."""

from datetime import datetime
from typing import List, Optional

from pydantic import UUID4, BaseModel, Field, model_validator

from rhesis.backend.app.schemas.test_set import TestSetExecutionRequest

#: The most runs one batch can start: test sets times experiment versions.
MAX_BATCH_RUNS = 50


class BatchExperiment(BaseModel):
    """An experiment version every test set in the batch runs with."""

    experiment_id: UUID4
    version: Optional[str] = None


class TestRunBatchCreate(BaseModel):
    """Run several test sets, or every set carrying a tag, against one endpoint."""

    test_set_ids: Optional[List[UUID4]] = Field(default=None, min_length=1)
    test_set_tag: Optional[str] = Field(
        default=None,
        min_length=1,
        description="Run every test set carrying this tag, looked up when the batch starts.",
    )
    endpoint_id: UUID4
    experiments: List[BatchExperiment] = Field(
        default_factory=list,
        description="Each test set runs once per experiment version. Empty runs each set once.",
    )
    run_settings: TestSetExecutionRequest = Field(default_factory=TestSetExecutionRequest)

    @model_validator(mode="after")
    def _one_target(self) -> "TestRunBatchCreate":
        if (self.test_set_ids is None) == (self.test_set_tag is None):
            raise ValueError("Send either test_set_ids or test_set_tag.")
        settings = self.run_settings
        # Outputs belong to one test set's run, so reuse needs exactly that one set.
        if settings.reference_test_run_id and len(self.test_set_ids or []) != 1:
            raise ValueError("Reusing outputs needs exactly one test set in test_set_ids.")
        if settings.experiment_id or settings.version or settings.environment:
            raise ValueError("Pick experiments with experiments, not run_settings.")
        return self


class SkippedTestSet(BaseModel):
    """A test set the batch left out because it had nothing to run."""

    test_set: str
    reason: str


class TestRunBatchMember(BaseModel):
    test_set_id: UUID4
    test_set_name: str
    experiment_id: Optional[UUID4] = None
    version: Optional[str] = None
    test_configuration_id: UUID4
    test_run_id: Optional[UUID4] = None
    test_run_name: Optional[str] = None


class TestRunBatchOut(BaseModel):
    """``batch_id`` is empty when the batch is a single run."""

    batch_id: Optional[str] = None
    name: Optional[str] = None
    test_set_tag: Optional[str] = None
    members: List[TestRunBatchMember]
    #: Sets carrying the tag that had nothing to run, so the batch left them out.
    skipped: List[SkippedTestSet] = Field(default_factory=list)


class TestRunBatchRename(BaseModel):
    name: str = Field(min_length=1, max_length=255)

    @model_validator(mode="after")
    def _not_blank(self) -> "TestRunBatchRename":
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("A batch name can't be blank.")
        return self


# --- reading a batch ---------------------------------------------------------------------------


class NamedRef(BaseModel):
    id: UUID4
    name: Optional[str] = None


class BatchTestSetRef(NamedRef):
    #: The set's type, e.g. "Single-Turn".
    type: Optional[str] = None


class BatchExperimentRef(BaseModel):
    experiment_id: UUID4
    name: Optional[str] = None
    version: Optional[str] = None


class BatchTotals(BaseModel):
    """Results so far, summed over the batch's runs. ``total_tests`` is what will run."""

    total_tests: int = 0
    results: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    total_cost_usd: float = 0


class TestRunBatchSummary(BaseModel):
    """One batch as a row: what it ran and how it went so far."""

    batch_id: str
    #: Given when the batch starts; batches from before names have none.
    name: Optional[str] = None
    created_at: datetime
    test_set_tag: Optional[str] = None
    tests_tagged: List[str] = Field(default_factory=list)
    #: "any" (default) or "all" of those tags.
    tests_tagged_match: str = "any"
    status: str
    #: The sets the batch ran, each once, in run order.
    test_sets: List[BatchTestSetRef] = Field(default_factory=list)
    #: The experiment versions the batch ran, each once, in run order.
    experiments: List[BatchExperimentRef] = Field(default_factory=list)
    run_count: int
    runs_done: int
    endpoint: Optional[NamedRef] = None
    schedule: Optional[NamedRef] = None
    #: "schedule" when a schedule started the batch at its run time.
    trigger: str = "manual"
    #: Sets carrying the tag that had nothing to run, so the batch left them out.
    skipped: List[SkippedTestSet] = Field(default_factory=list)
    totals: BatchTotals


class TestRunBatchRun(BaseModel):
    id: UUID4
    name: Optional[str] = None
    status: Optional[str] = None
    test_set: Optional[NamedRef] = None
    experiment_id: Optional[UUID4] = None
    version: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    totals: BatchTotals


class TestRunBatchSettings(BaseModel):
    """What every run of the batch shared, read from its first run."""

    #: What a run that names no model of its own would be given, so a reader can
    #: see what "Default" points at. Null when it cannot be worked out.
    default_execution_model: Optional[str] = None
    default_evaluation_model: Optional[str] = None
    execution_mode: Optional[str] = None
    repeats: int = 1
    metrics_source: Optional[str] = None
    metrics: List[NamedRef] = Field(default_factory=list)
    execution_model_id: Optional[UUID4] = None
    evaluation_model_id: Optional[UUID4] = None
    experiments: List[BatchExperiment] = Field(default_factory=list)


class TestRunBatchDetail(TestRunBatchSummary):
    runs: List[TestRunBatchRun]
    settings: TestRunBatchSettings
    #: The batch before this one from the same tag or schedule, to compare against.
    previous_batch_id: Optional[str] = None
