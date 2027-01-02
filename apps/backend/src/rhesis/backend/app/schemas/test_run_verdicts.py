"""The verdict matrix: metric rows grouped by requirement, one encoded string
of per-test verdicts per row. See ``services/test_run.py:get_verdict_matrix``.

Cell alphabet, one character per test per metric row:
    ``.`` pending   ``P`` passed   ``F`` failed
    ``S`` scored (no pass/fail threshold)   ``E`` error   ``X`` not applicable
"""

from typing import List, Optional

from pydantic import UUID4, BaseModel, Field

from rhesis.backend.app.schemas.base import Base


class VerdictKpis(BaseModel):
    pass_rate: Optional[float] = None
    tests_executed: int = 0
    tests_total: int = 0
    verdicts_resolved: int = 0
    verdicts_planned: int = 0
    failures: int = 0
    annotations_count: int = 0
    # Tests played several times where some trials passed and others failed.
    mixed_tests: int = 0
    # Over those tests' trials: how many passed, of the ones that passed, failed or errored.
    trials_passed: int = 0
    trials_judged: int = 0


class VerdictRequirement(BaseModel):
    id: Optional[UUID4] = None
    name: str
    metric_keys: List[str]
    # Each test's own outcome, one char per column in test_ids' order, "X"
    # outside this requirement. Lets the grid show a requirement's tests even
    # when it has no metric rows to carry them.
    test_status: str


class VerdictRow(BaseModel):
    requirement_id: Optional[UUID4] = None
    metric_key: str
    metric_name: str
    metric_id: Optional[UUID4] = None
    ambiguous: bool = False
    # Scored on every multi-turn test by the platform, not set on a requirement.
    builtin: bool = False
    verdicts: str
    overrides: str
    passed: int = 0
    failed: int = 0
    pending: int = 0


class VerdictMatrix(Base):
    test_run_id: UUID4
    project_id: Optional[UUID4] = None
    status: str
    is_terminal: bool
    version: int = 0
    test_ids: Optional[List[UUID4]] = None
    test_status: str = ""
    # Execution phase offsets, in deciseconds from this run's timing origin,
    # aligned to test_ids' order (None where a phase wasn't reached or wasn't
    # recorded). They drive the Summary grid's animation; when absent the grid
    # renders settled. Sequential execution never reports a generating->
    # evaluating boundary, so test_generated_ds is empty for those runs.
    test_started_ds: Optional[List[Optional[int]]] = None
    test_generated_ds: Optional[List[Optional[int]]] = None
    test_resolved_ds: Optional[List[Optional[int]]] = None
    # How far into the run the server is right now, same units and origin.
    # Computed server-side so the client never has to reconcile clock skew.
    elapsed_ds: Optional[int] = None
    requirements: List[VerdictRequirement] = Field(default_factory=list)
    rows: List[VerdictRow] = Field(default_factory=list)
    kpis: VerdictKpis = Field(default_factory=VerdictKpis)
