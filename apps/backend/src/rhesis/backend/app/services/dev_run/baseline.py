"""Which run a comparison measures against (contract 10.6).

``merged`` takes only non-local runs on a clean tree whose sha is on the default branch, so
a developer's own runs never become the project's baseline. ``previous`` takes the newest
earlier local run of the same session (else the same user) on another code version.
``auto`` tries merged, then previous.
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import false, or_, true
from sqlalchemy.orm import Query, Session

from rhesis.backend.app.constants import BaselineKind, DevRunError, RunOrigin
from rhesis.backend.app.models.code_version import CodeVersion
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.status import Status
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem
from rhesis.backend.jobs.enums import RunStatus

_SDK_CONNECTION = "sdk_connection"
_FUNCTION_NAME = "function_name"


def _function_of(endpoint: Optional[Endpoint]) -> Optional[str]:
    metadata = endpoint.endpoint_metadata if endpoint is not None else None
    if not isinstance(metadata, dict):
        return None
    return (metadata.get(_SDK_CONNECTION) or {}).get(_FUNCTION_NAME)


def _same_function(db: Session, endpoint: Endpoint) -> List[Any]:
    """The run's endpoint, and every SDK endpoint of the project serving the same function,
    so a CI run on another environment can be a local run's baseline."""
    function = _function_of(endpoint)
    if function is None:
        return [endpoint.id]
    others = db.query(Endpoint).filter(
        Endpoint.project_id == endpoint.project_id, Endpoint.deleted_at.is_(None)
    )
    return [
        endpoint.id,
        *(e.id for e in others if e.id != endpoint.id and _function_of(e) == function),
    ]


def _candidates(db: Session, run: TestRun) -> Query:
    """Earlier completed runs of the same test set on the same function."""
    configuration = run.test_configuration
    endpoints = _same_function(db, configuration.endpoint)
    return (
        db.query(TestRun)
        .join(TestConfiguration, TestRun.test_configuration_id == TestConfiguration.id)
        .join(Status, TestRun.status_id == Status.id)
        .filter(
            TestRun.project_id == run.project_id,
            TestRun.id != run.id,
            TestRun.deleted_at.is_(None),
            TestRun.created_at < run.created_at,
            TestConfiguration.test_set_id == configuration.test_set_id,
            TestConfiguration.endpoint_id.in_(endpoints),
            Status.name == RunStatus.COMPLETED.value,
        )
        .order_by(TestRun.created_at.desc())
    )


def merged_baseline(db: Session, run: TestRun) -> Optional[TestRun]:
    return (
        _candidates(db, run)
        .join(CodeVersion, TestRun.code_version_id == CodeVersion.id)
        .filter(
            TestRun.origin != RunOrigin.LOCAL.value,
            CodeVersion.dirty == false(),
            CodeVersion.on_main == true(),
        )
        .first()
    )


def previous_baseline(db: Session, run: TestRun) -> Optional[TestRun]:
    query = _candidates(db, run).filter(TestRun.origin == RunOrigin.LOCAL.value)
    if run.code_version_id is not None:
        query = query.filter(
            or_(TestRun.code_version_id.is_(None), TestRun.code_version_id != run.code_version_id)
        )
    if run.dev_session_id is not None:
        found = query.filter(TestRun.dev_session_id == run.dev_session_id).first()
        if found is not None:
            return found
    return query.filter(TestRun.user_id == run.user_id).first()


def _problem(status: int, code: DevRunError, message: str, fix: str) -> DevSessionProblem:
    return DevSessionProblem(status, code, message, fix)


def _explicit(db: Session, run: TestRun, baseline_id: str) -> TestRun:
    try:
        found = db.get(TestRun, UUID(baseline_id))
    except ValueError:
        found = None
    if found is None or found.deleted_at is not None:
        raise _problem(
            404,
            DevRunError.RUN_NOT_FOUND,
            f"No baseline run {baseline_id} in a project you can read.",
            "Pass baseline as auto, merged, previous, or the id of an earlier run.",
        )
    if found.id == run.id or found.project_id != run.project_id:
        raise _problem(
            422,
            DevRunError.BASELINE_NOT_COMPARABLE,
            "A run can only be compared with another run of the same project.",
            "Pass the id of an earlier run of this project, or baseline=auto.",
        )
    return found


def choose_baseline(db: Session, run: TestRun, baseline: str) -> Tuple[TestRun, BaselineKind]:
    if baseline not in {k.value for k in BaselineKind if k != BaselineKind.EXPLICIT}:
        return _explicit(db, run, baseline), BaselineKind.EXPLICIT
    kind = BaselineKind(baseline)
    if kind in (BaselineKind.AUTO, BaselineKind.MERGED):
        found = merged_baseline(db, run)
        if found is not None:
            return found, BaselineKind.MERGED
        if kind == BaselineKind.MERGED:
            raise _problem(
                404,
                DevRunError.NO_MERGED_BASELINE,
                "No completed run of this test set on a clean checkout of main.",
                "Compare with baseline=previous. A merged baseline is a run that is not local "
                "(from the platform or CI) of the agent on a clean checkout of main.",
            )
    found = previous_baseline(db, run)
    if found is None:
        raise _problem(
            404,
            DevRunError.NO_BASELINE,
            "No earlier completed run of this test set on another code version.",
            "Run the test set before your change, then again after it, and compare the second.",
        )
    return found, BaselineKind.PREVIOUS
