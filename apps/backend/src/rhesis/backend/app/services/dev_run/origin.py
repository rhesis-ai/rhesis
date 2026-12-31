"""Where a run came from: carried on its configuration and stamped on the run when it
is created, before it is dispatched."""

from __future__ import annotations

from typing import Any, Dict, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import RunOrigin
from rhesis.backend.app.models.code_version import CodeVersion
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.version_info import VERSION_INFO_KEY, VERSION_INFO_SOURCE_KEY

#: ``test_configuration.attributes`` key ``rhesis run`` sets.
DEV_RUN_KEY = "dev_run"
SOURCE_SDK = "sdk"


def dev_run_attributes(
    dev_work_id: Any,
    code_version: Optional[CodeVersion],
    origin: RunOrigin,
) -> Dict[str, Any]:
    """What a run started from a branch's work carries."""
    return {
        "origin": origin.value,
        "dev_work_id": str(dev_work_id) if dev_work_id else None,
        "code_version_id": str(code_version.id) if code_version else None,
    }


def version_info_of(code_version: CodeVersion) -> Dict[str, Any]:
    """What the run header shows as the run's version: the short sha and changed files."""
    return {
        "git_sha": (code_version.git_sha or "")[:7],
        "dirty": len(code_version.dirty_files or []),
    }


def _of_rescored_run(db: Session, config_attributes: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A re-score of a development run is one too: it judges the same unfinished code. Without
    the branch's work, so it never becomes a baseline."""
    reference_id = config_attributes.get("reference_test_run_id")
    reference = db.get(TestRun, UUID(str(reference_id))) if reference_id else None
    if reference is None or reference.origin != RunOrigin.LOCAL.value:
        return None
    return {"origin": reference.origin, "code_version_id": reference.code_version_id}


def stamp_dev_run(db: Session, test_run: TestRun, config_attributes: Dict[str, Any]) -> None:
    """Copy origin, work and code version onto the new run; show the code as its version."""
    dev_run = config_attributes.get(DEV_RUN_KEY) or _of_rescored_run(db, config_attributes)
    if not isinstance(dev_run, dict):
        return
    test_run.origin = RunOrigin(dev_run.get("origin", RunOrigin.PLATFORM.value)).value
    test_run.dev_work_id = dev_run.get("dev_work_id")
    test_run.code_version_id = dev_run.get("code_version_id")
    code_version_id = test_run.code_version_id
    code_version = db.get(CodeVersion, code_version_id) if code_version_id else None
    attributes = dict(test_run.attributes or {})
    if code_version is not None:
        # The run header shows version_info, so the code version needs no new UI there.
        attributes[VERSION_INFO_KEY] = version_info_of(code_version)
        attributes[VERSION_INFO_SOURCE_KEY] = SOURCE_SDK
    test_run.attributes = attributes
    db.flush()
