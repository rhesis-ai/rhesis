"""Shapes of `rhesis check`, `rhesis run` and the run summary (contract sections 6, 7, 9.4)."""

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rhesis.backend.app.constants import MAX_RUN_REPEATS
from rhesis.backend.app.schemas.test_set import ExecutionMetric


class RunAgentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    test_set_id: str = Field(..., description="The test set to run (id, nano id or slug).")
    function: Optional[str] = Field(
        None, max_length=255, description="The @endpoint function name the agent registered."
    )
    endpoint_id: Optional[str] = Field(None, description="Instead of function.")
    repeats: int = Field(3, ge=1, le=MAX_RUN_REPEATS)
    metrics: Optional[List[ExecutionMetric]] = None
    tests_tagged: List[str] = Field(default_factory=list)
    probes: Optional[List[str]] = Field(
        None,
        description="Probes to read before and after each test. Default: every probe the "
        "agent registered; [] for none.",
    )
    dry_run: bool = False
    max_cost_usd: Optional[float] = Field(None, gt=0)
    title: Optional[str] = Field(
        None,
        min_length=1,
        max_length=200,
        description="Names this branch's work, e.g. the developer's request. Default: the branch.",
    )

    @model_validator(mode="after")
    def _function_or_endpoint(self) -> "RunAgentRequest":
        if bool(self.function) == bool(self.endpoint_id):
            raise ValueError("Pass exactly one of function or endpoint_id.")
        return self


class Range(BaseModel):
    low: float
    high: float


class CostRange(BaseModel):
    low: float
    high: float
    agent: Optional[Range] = None
    rhesis: Range


class RunEstimate(BaseModel):
    dry_run: bool
    conversations: int
    tests: int
    repeats: int
    cost_usd: CostRange
    minutes: Range
    basis: str
    probes: List[str] = Field(default_factory=list)
    execution: str
    note: Optional[str] = None


class RunStarted(BaseModel):
    test_run_id: str
    task_id: str
    status: str
    estimate: RunEstimate
    url: str


class CompareRunsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline: str = Field(
        "auto",
        max_length=64,
        description="auto (merged, else previous), merged, previous, or a run id.",
    )
    metric_ids: Optional[List[str]] = Field(
        None, description="Compare only these metrics. Default: every metric in both runs."
    )
