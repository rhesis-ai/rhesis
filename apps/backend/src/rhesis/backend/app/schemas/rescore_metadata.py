"""Pydantic validation for the ``Job.job_metadata`` a trace re-score writes.

Same contract as ``schemas/metric_tuning_metadata.py``: the column is shared with
other writers, so ``extra="allow"`` round-trips unrecognized keys rather than
dropping them, ``parse_rescore_metadata`` is total (garbage becomes an
all-defaults model), and the job dumps with ``model_dump(mode="json")``.

The counts are keyed by metric *name*, not id, because that is what the stored
results on a span are keyed by. ``metrics`` is the names the job was queued with,
so a drawer reopened later labels the strips with what this job is judging rather
than what the project lists now.
"""

import logging
from typing import Any, Dict, List, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger(__name__)


class RescoreMetricCount(BaseModel):
    """One metric's verdicts so far, over the traces the job has finished."""

    model_config = ConfigDict(extra="allow")

    passed: int = 0
    failed: int = 0


class RescoreMetadata(BaseModel):
    """What a re-score reports on its job row while it runs."""

    model_config = ConfigDict(extra="allow")

    #: Traces judged without error.
    rescored: int = 0
    #: Traces the job could not judge.
    failed: int = 0
    #: Traces the job was given, written when it is queued.
    traces: Optional[int] = None
    #: The names of the metrics the job judges with, written when it is queued.
    metrics: List[str] = Field(default_factory=list)
    #: Each metric's verdicts, by metric name.
    metric_counts: Dict[str, RescoreMetricCount] = Field(default_factory=dict)


def parse_rescore_metadata(raw: Optional[Mapping[str, Any]]) -> RescoreMetadata:
    """Parse a re-score job's ``job_metadata``. Never raises, as above."""
    try:
        return RescoreMetadata.model_validate(raw or {})
    except ValidationError:
        logger.warning("Failed to parse re-score job metadata %r; using defaults", raw)
        return RescoreMetadata()
