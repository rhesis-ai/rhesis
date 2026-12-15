"""Where a run came from: carried on its configuration and stamped on the run when it
is created, before it is dispatched."""

from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import RunOrigin
from rhesis.backend.app.models.code_version import CodeVersion
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.version_info import VERSION_INFO_KEY, VERSION_INFO_SOURCE_KEY

#: ``test_configuration.attributes`` key ``run_agent`` sets.
DEV_RUN_KEY = "dev_run"
SOURCE_SDK = "sdk"


#: Run attribute holding the estimate's high end, counted against the budget until it ends.
ESTIMATE_KEY = "estimate_usd"


def dev_run_attributes(
    dev_session_id: Any,
    code_version: Optional[CodeVersion],
    estimate_usd: Optional[float] = None,
) -> Dict[str, Any]:
    """What a local run started from a session carries."""
    return {
        "origin": RunOrigin.LOCAL.value,
        "dev_session_id": str(dev_session_id) if dev_session_id else None,
        "code_version_id": str(code_version.id) if code_version else None,
        ESTIMATE_KEY: estimate_usd,
    }


def version_info_of(code_version: CodeVersion) -> Dict[str, Any]:
    """What the run header shows as the run's version: the short sha and changed files."""
    return {
        "git_sha": (code_version.git_sha or "")[:7],
        "dirty": len(code_version.dirty_files or []),
    }


def stamp_dev_run(db: Session, test_run: TestRun, config_attributes: Dict[str, Any]) -> None:
    """Copy origin, session and code version onto the new run; show the code as its version."""
    dev_run = config_attributes.get(DEV_RUN_KEY)
    if not isinstance(dev_run, dict):
        return
    test_run.origin = RunOrigin(dev_run.get("origin", RunOrigin.PLATFORM.value)).value
    test_run.dev_session_id = dev_run.get("dev_session_id")
    test_run.code_version_id = dev_run.get("code_version_id")
    code_version_id = test_run.code_version_id
    code_version = db.get(CodeVersion, code_version_id) if code_version_id else None
    attributes = dict(test_run.attributes or {})
    if dev_run.get(ESTIMATE_KEY) is not None:
        attributes[ESTIMATE_KEY] = dev_run[ESTIMATE_KEY]
    if code_version is not None:
        # The run header shows version_info, so the code version needs no new UI there.
        attributes[VERSION_INFO_KEY] = version_info_of(code_version)
        attributes[VERSION_INFO_SOURCE_KEY] = SOURCE_SDK
    test_run.attributes = attributes
    db.flush()
