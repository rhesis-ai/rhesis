"""Shapes of `rhesis check`, `rhesis run` and the run summary (contract sections 6, 7, 9.4)."""

from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rhesis.backend.app.constants import MAX_RUN_TRIALS, REPEATS_RENAMED
from rhesis.backend.app.schemas.test_set import ExecutionMetric, RunVersions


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
    trials: int = Field(3, ge=1, le=MAX_RUN_TRIALS)
    metrics: Optional[List[ExecutionMetric]] = None
    tests_tagged: List[str] = Field(default_factory=list)
    probes: Optional[List[str]] = Field(
        None,
        description="Probes to read before and after each test. Default: every probe the "
        "agent registered; [] for none.",
    )
    dev: bool = Field(
        False,
        description="A development run, made while working on the agent. Insights leave it out.",
    )
    versions: Optional[RunVersions] = Field(
        None,
        description="For a test set kept as a file: the versions its sync returned. Default: "
        "the ones the test set shows.",
    )

    @model_validator(mode="before")
    @classmethod
    def refuse_the_old_name(cls, data: Any) -> Any:
        if isinstance(data, dict) and "repeats" in data:
            raise ValueError(REPEATS_RENAMED)
        return data

    @model_validator(mode="after")
    def versions_name_their_test_set(self) -> "RunAgentRequest":
        if self.versions is not None and self.test_set_id is None:
            raise ValueError("versions needs the test_set_id they belong to")
        return self


class RunTestSet(BaseModel):
    id: str
    name: str


class RunStarted(BaseModel):
    test_run_id: str
    task_id: str
    status: str
    test_set: Optional[RunTestSet] = None
    tests: int
    held_out: int = 0
    probes: List[str] = Field(default_factory=list)
    execution: str
    note: Optional[str] = None
    url: str


class CompareRunsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline: str = Field(
        "auto",
        max_length=64,
        description="auto (this branch's previous run on other code, else the default branch's), "
        "previous, default_branch (the default branch's newest regular run, also when this branch "
        "has runs), "
        "or a run id.",
    )
    default_branch: Optional[str] = Field(
        None,
        max_length=255,
        description="The repository's default branch, for baseline default_branch. Without it, "
        "the one its test set files were synced from, else main or master.",
    )
