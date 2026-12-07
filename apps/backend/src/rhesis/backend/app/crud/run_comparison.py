from typing import Any, Dict, List, Optional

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


def get_session_comparisons(db: Session, dev_session_id: Any) -> List[RunComparison]:
    """A dev session's comparisons, oldest first."""
    return (
        db.query(RunComparison)
        .filter(
            RunComparison.dev_session_id == dev_session_id,
            RunComparison.deleted_at.is_(None),
        )
        .order_by(RunComparison.created_at, RunComparison.id)
        .all()
    )
