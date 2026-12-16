from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.models.run_comparison import RunComparison
from rhesis.backend.app.models.test_run import TestRun


def add_comparison(
    db: Session,
    test_run: TestRun,
    baseline: TestRun,
    baseline_kind: str,
    verdict: str,
    method: str,
    result: Dict[str, Any],
    dev_session_id: Optional[Any] = None,
) -> RunComparison:
    comparison = RunComparison(
        organization_id=test_run.organization_id,
        project_id=test_run.project_id,
        test_run_id=test_run.id,
        baseline_run_id=baseline.id,
        baseline_kind=baseline_kind,
        dev_session_id=dev_session_id,
        verdict=verdict,
        method=method,
        result=result,
    )
    db.add(comparison)
    db.flush()
    return comparison


def latest_comparison(
    db: Session, test_run_id: Any, baseline_run_id: Any
) -> Optional[RunComparison]:
    """The newest stored comparison of this run with this baseline."""
    return (
        db.query(RunComparison)
        .filter(
            RunComparison.test_run_id == test_run_id,
            RunComparison.baseline_run_id == baseline_run_id,
        )
        .order_by(RunComparison.created_at.desc())
        .first()
    )
