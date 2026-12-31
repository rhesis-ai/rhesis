from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class InsightsResponse(BaseModel):
    """Uniform envelope returned by GET /insights and each entry of POST /insights/query."""

    entity: str
    dimensions: List[str]
    measures: List[str]
    rows: List[Dict[str, Any]]
    # Set only when grouping by period.
    time_grain: Optional[str] = None


class InsightsRunScope(BaseModel):
    """Which test runs count. The database finds them, so any number can match."""

    created_after: Optional[datetime] = None
    # Runs carrying any of these, ignoring case. Empty means every run.
    tags: List[str] = Field(default_factory=list)
    include_experiments: bool = True
    # Runs of `rhesis run --dev`, often on unfinished code.
    include_dev_runs: bool = True
    # Production results belong to no run, so a scope leaves them out unless this is set.
    include_production: bool = False


class InsightsQuery(BaseModel):
    """One entity/group_by/measures request -- the body shape of a single
    GET /insights call, reused as one entry in POST /insights/query."""

    entity: str
    group_by: List[str] = Field(default_factory=list)
    measures: List[str] = Field(default_factory=lambda: ["count"])
    filters: Dict[str, List[str]] = Field(default_factory=dict)
    runs: Optional[InsightsRunScope] = None
    months: Optional[int] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    time_grain: str = "month"
    order_by: List[str] = Field(default_factory=list)
    limit: Optional[int] = None
    min_count: Optional[int] = None


class InsightsTestsQuery(BaseModel):
    """The tests behind an Insights number: those with a matching result or metric verdict."""

    entity: Literal["test_result", "metric"] = "test_result"
    outcome: Literal["pass", "fail", "all"] = "all"
    filters: Dict[str, List[str]] = Field(default_factory=dict)
    runs: Optional[InsightsRunScope] = None


class InsightsIdsResponse(BaseModel):
    """Distinct entity IDs matching Insights filters + optional outcome.

    Same filter universe as GET /insights; different verb (resolve IDs, not
    aggregate). Used for drill-down (e.g. failed-tests list under a chart slice).
    """

    entity: str
    ids: List[str]
