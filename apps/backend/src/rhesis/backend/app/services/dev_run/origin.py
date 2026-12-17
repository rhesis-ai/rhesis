"""Where a run came from: carried in its run_config and stamped on the run when it is
created, before it is dispatched."""

from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import RunOrigin
from rhesis.backend.app.models.code_version import CodeVersion
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.run_config import RunConfigKey
from rhesis.backend.app.services.version_info import VERSION_INFO_KEY, VERSION_INFO_SOURCE_KEY

#: ``run_config`` key ``rhesis run`` sets.
DEV_RUN_KEY = RunConfigKey.DEV_RUN.value
SOURCE_SDK = "sdk"


def dev_run_attributes(
    dev_work_id: Any,
    code_version: Optional[CodeVersion],
) -> Dict[str, Any]:
    """What a local run started from a branch's work carries."""
    return {
        "origin": RunOrigin.LOCAL.value,
        "dev_work_id": str(dev_work_id) if dev_work_id else None,
        "code_version_id": str(code_version.id) if code_version else None,
    }


def version_info_of(code_version: CodeVersion) -> Dict[str, Any]:
    """What the run header shows as the run's version: the short sha and changed files."""
    return {
        "git_sha": (code_version.git_sha or "")[:7],
        "dirty": len(code_version.dirty_files or []),
    }


def stamp_dev_run(db: Session, test_run: TestRun, run_config: Dict[str, Any]) -> None:
    """Copy origin, work and code version onto the new run; show the code as its version."""
    dev_run = run_config.get(DEV_RUN_KEY)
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
