"""What a finished run records for the development cycle: Rhesis-side usage, the code it
ran on, what its models were sent, and its probe reads' results."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import RunWarning
from rhesis.backend.app.crud.probe_read import link_probe_reads
from rhesis.backend.app.models.code_version import CodeVersion
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.dev_run.code_version import (
    fingerprint,
    take_run_code,
    upsert_code_version,
)
from rhesis.backend.app.services.dev_run.origin import version_info_of
from rhesis.backend.app.services.dev_run.run_usage import take_run_usage
from rhesis.backend.app.services.dev_run.surface import attach_surface
from rhesis.backend.app.services.version_info import VERSION_INFO_KEY

logger = logging.getLogger(__name__)

#: Run attribute holding the run's ``RunWarning`` codes.
WARNINGS_KEY = "run_warnings"
RHESIS_USAGE_KEY = "rhesis_usage"


def recorded_rhesis_cost(attributes: Optional[Dict[str, Any]]) -> float:
    """What a finished run's Penelope and judge calls cost, as completion stored it."""
    return float(((attributes or {}).get(RHESIS_USAGE_KEY) or {}).get("cost_usd") or 0.0)


def _add_warning(attributes: Dict[str, Any], warning: RunWarning) -> None:
    attributes[WARNINGS_KEY] = list(dict.fromkeys([*attributes.get(WARNINGS_KEY, []), warning]))


def _settle_code_version(db: Session, test_run: TestRun, attributes: Dict[str, Any]) -> None:
    """The run's code version is what its first test reported, which beats the state the
    agent registered with (files read per call can change without a restart). Warn when
    the tests reported more than one."""
    reported = take_run_code(str(test_run.id))
    if not reported or not reported.get("first"):
        return
    first = reported["first"]
    current = db.get(CodeVersion, test_run.code_version_id) if test_run.code_version_id else None
    if current is None or current.fingerprint != fingerprint(first):
        stored = upsert_code_version(
            db, first, str(test_run.organization_id), str(test_run.project_id)
        )
        if stored is not None:
            test_run.code_version_id = stored.id
            attributes[VERSION_INFO_KEY] = version_info_of(stored)
    if reported.get("fingerprints", 0) > 1:
        _add_warning(attributes, RunWarning.CODE_CHANGED_DURING_RUN)


def finalize_run(db: Session, test_run: TestRun) -> None:
    """Record usage, code version and surface. Never raises."""
    try:
        with db.begin_nested():
            attributes = dict(test_run.attributes or {})
            usage = take_run_usage(str(test_run.id))
            if usage is not None:
                attributes[RHESIS_USAGE_KEY] = usage
            _settle_code_version(db, test_run, attributes)
            attach_surface(db, test_run)
            link_probe_reads(db, test_run.id)
            test_run.attributes = attributes
            db.flush()
    except Exception:
        logger.warning("Could not finalize run %s", test_run.id, exc_info=True)
