"""Shapes of `rhesis check`, `rhesis run` and the run summary (contract sections 6, 7, 9.4)."""

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rhesis.backend.app.constants import MAX_RUN_REPEATS
from rhesis.backend.app.schemas.test_set import ExecutionMetric


class RunAgentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    test_set_id: Optional[str] = Field(
        None,
        description="The test set to run (id, nano id or slug). Default: the one this branch's "
        "work created or used after its last run, else the one that run used.",
    )
    function: Optional[str] = Field(
        None,
        max_length=255,
        description="The @endpoint function name. Default: the only one this checkout serves.",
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
    title: Optional[str] = Field(
        None,
        min_length=1,
        max_length=200,
        description="Names this branch's work, e.g. the developer's request. Default: the branch.",
    )

    @model_validator(mode="after")
    def _function_or_endpoint(self) -> "RunAgentRequest":
        if self.function and self.endpoint_id:
            raise ValueError("Pass function or endpoint_id, not both.")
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
    conversations: int
    tests: int
    repeats: int
    cost_usd: CostRange
    minutes: Range
    basis: str
    probes: List[str] = Field(default_factory=list)
    execution: str
    note: Optional[str] = None


class RunTestSet(BaseModel):
    id: str
    name: str


class RunStarted(BaseModel):
    test_run_id: str
    task_id: str
    status: str
    test_set: Optional[RunTestSet] = None
    estimate: RunEstimate
    url: str


class CompareRunsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline: str = Field(
        "auto",
        max_length=64,
        description="auto (this branch's previous run on other code), previous, or a run id.",
    )
    metric_ids: Optional[List[str]] = Field(
        None, description="Compare only these metrics. Default: every metric in both runs."
    )
