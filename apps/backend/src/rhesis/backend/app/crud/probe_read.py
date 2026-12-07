"""Probe reads: the state each probe read before and after each test of a run."""

from typing import Any, Dict, List

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import ProbePhase
from rhesis.backend.app.models.probe_read import ProbeRead
from rhesis.backend.app.models.test_result import TestResult


def add_probe_reads(db: Session, rows: List[ProbeRead]) -> None:
    """Stage the rows; the caller commits."""
    db.add_all(rows)
    db.flush()


def link_probe_reads(db: Session, test_run_id: Any) -> None:
    """Give each read of the run its test result, matched by test and repeat. No commit."""
    db.execute(
        update(ProbeRead)
        .where(
            ProbeRead.test_run_id == test_run_id,
            ProbeRead.test_result_id.is_(None),
            TestResult.test_run_id == ProbeRead.test_run_id,
            TestResult.test_id == ProbeRead.test_id,
            TestResult.repeat_index == ProbeRead.repeat_index,
            TestResult.deleted_at.is_(None),
        )
        .values(test_result_id=TestResult.id)
        .execution_options(synchronize_session=False)
    )


def failed_reads(db: Session, test_run_id: Any) -> List[Dict[str, Any]]:
    """Per probe, how many tests had a failed read and the first error seen."""
    rows = (
        db.query(
            ProbeRead.probe_name,
            func.count(func.distinct(func.concat(ProbeRead.test_id, ":", ProbeRead.repeat_index))),
            func.min(ProbeRead.error),
        )
        .filter(
            ProbeRead.test_run_id == test_run_id,
            ProbeRead.error.isnot(None),
            ProbeRead.deleted_at.is_(None),
        )
        .group_by(ProbeRead.probe_name)
        .order_by(ProbeRead.probe_name)
        .all()
    )
    return [{"probe": name, "tests": tests, "error": error} for name, tests, error in rows]


def probe_names(db: Session, test_run_id: Any) -> List[str]:
    """The probes that read state for the run."""
    rows = (
        db.query(ProbeRead.probe_name)
        .filter(
            ProbeRead.test_run_id == test_run_id,
            ProbeRead.phase == ProbePhase.AFTER.value,
            ProbeRead.deleted_at.is_(None),
        )
        .distinct()
        .all()
    )
    return sorted(name for (name,) in rows)
