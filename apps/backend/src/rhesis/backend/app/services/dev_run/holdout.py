"""The holdout of a test set kept as a file: tests whose results a coding agent sees only as a
total, so it can't fit the agent it works on to them.

A test is held out by its key alone. It keeps its side when it is edited or other tests come and
go, or results already seen would move into the holdout.
"""

from __future__ import annotations

import hashlib
from typing import Iterable, Optional, Set

from sqlalchemy.orm import Session

from rhesis.backend.app.crud.test import get_test_keys
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.services.test_set import HOLDOUT_KEY, run_versions


def is_held_out(key: Optional[str], share: Optional[float]) -> bool:
    if not key or not share:
        return False
    digest = hashlib.sha256(key.encode()).digest()
    return int.from_bytes(digest[:8], "big") < share * 2**64


def run_holdout(run: TestRun) -> Optional[float]:
    """The share the run's versions were synced with, else the one its test set shows."""
    configuration = run.test_configuration
    if configuration is None:
        return None
    if versions := run_versions(configuration.attributes):
        return versions.get(HOLDOUT_KEY)
    return shown_holdout(configuration.test_set)


def shown_holdout(test_set: Optional[TestSet]) -> Optional[float]:
    return ((test_set.file_source if test_set else None) or {}).get(HOLDOUT_KEY)


def held_out_tests(db: Session, runs: Iterable[TestRun]) -> Set[str]:
    """The ids of the tests held out in any of ``runs``."""
    held_out: Set[str] = set()
    for run in runs:
        if share := run_holdout(run):
            keys = get_test_keys(db, run.id)
            held_out |= {str(test_id) for test_id, key in keys if is_held_out(key, share)}
    return held_out
