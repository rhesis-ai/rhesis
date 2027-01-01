"""Which run a comparison measures against (contract 10.6).

``previous`` (and ``auto``) takes the newest earlier `rhesis run` of the same test set on another
code version and the same git branch: this checkout's own work first, then another checkout of
the branch. A branch without one is compared with the default branch's newest, which it started
from. A run on any other branch is never the baseline: its code differs for other reasons.
``default_branch`` skips the branch's own runs, for a pull request's check: what matters there is
what a merge would change, not what the last push did. There the same code may be the baseline:
a branch without a change yet must not be compared with an older version of the agent.
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Query, Session

from rhesis.backend.app.constants import BaselineKind, DevRunError, RunOrigin
from rhesis.backend.app.models.dev_work import DevWork
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.status import Status
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.dev_work.errors import DevWorkProblem
from rhesis.backend.jobs.enums import RunStatus

_SDK_CONNECTION = "sdk_connection"
_FUNCTION_NAME = "function_name"
_USUAL_DEFAULT_BRANCHES = ("main", "master")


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


def previous_baseline(
    db: Session,
    run: TestRun,
    default_branch_only: bool = False,
    default_branch: Optional[str] = None,
) -> Optional[TestRun]:
    if run.dev_work_id is None:
        return None
    query = _candidates(db, run).filter(TestRun.origin != RunOrigin.PLATFORM.value)
    if run.code_version_id is not None and not default_branch_only:
        query = query.filter(
            or_(TestRun.code_version_id.is_(None), TestRun.code_version_id != run.code_version_id)
        )
    default_branches = [default_branch] if default_branch else _default_branches(run)
    on_branch = query.join(DevWork, TestRun.dev_work_id == DevWork.id)
    on_default = on_branch.filter(DevWork.branch.in_(default_branches))
    if default_branch_only:
        # A development run on someone's own main may have code nobody else has.
        return on_default.filter(TestRun.origin != RunOrigin.LOCAL.value).first()
    found = query.filter(TestRun.dev_work_id == run.dev_work_id).first()
    if found is not None:
        return found
    group = db.get(DevWork, run.dev_work_id)
    if group is None:
        return None
    return on_branch.filter(DevWork.branch == group.branch).first() or on_default.first()


def _default_branches(run: TestRun) -> Sequence[str]:
    """The default branch when a sync from it said so, else what it is usually named."""
    test_set = run.test_configuration.test_set
    source = (test_set.file_source if test_set is not None else None) or {}
    if source.get("on_default_branch"):
        return [source["branch"]]
    return _USUAL_DEFAULT_BRANCHES


def baseline_branch(db: Session, run: TestRun, baseline: TestRun) -> Optional[str]:
    """The baseline's branch when it isn't the run's own."""
    groups = [db.get(DevWork, r.dev_work_id) if r.dev_work_id else None for r in (run, baseline)]
    own, other = (group.branch if group else None for group in groups)
    return other if other != own else None


def _explicit(db: Session, run: TestRun, baseline_id: str) -> TestRun:
    try:
        found = db.get(TestRun, UUID(baseline_id))
    except ValueError:
        found = None
    if found is None or found.deleted_at is not None:
        raise DevWorkProblem(
            404,
            DevRunError.RUN_NOT_FOUND,
            f"No baseline run {baseline_id} in a project you can read.",
            "Pass baseline as auto, previous, or the id of an earlier run.",
        )
    if found.id == run.id or found.project_id != run.project_id:
        raise DevWorkProblem(
            422,
            DevRunError.BASELINE_NOT_COMPARABLE,
            "A run can only be compared with another run of the same project.",
            "Pass the id of an earlier run of this project, or baseline=auto.",
        )
    return found


def choose_baseline(
    db: Session, run: TestRun, baseline: str, default_branch: Optional[str] = None
) -> Tuple[TestRun, BaselineKind]:
    if baseline not in {k.value for k in BaselineKind if k != BaselineKind.EXPLICIT}:
        return _explicit(db, run, baseline), BaselineKind.EXPLICIT
    only_default = baseline == BaselineKind.DEFAULT_BRANCH
    found = previous_baseline(db, run, only_default, default_branch)
    if found is None and only_default:
        raise DevWorkProblem(
            404,
            DevRunError.NO_BASELINE,
            "No earlier completed run of this test set on the default branch.",
            "Run the same tests on the default branch once, such as after each merge.",
        )
    if found is None:
        raise DevWorkProblem(
            404,
            DevRunError.NO_BASELINE,
            "No earlier completed run of this test set on other code, on this branch or the "
            "default one.",
            "This run is the baseline. After a change, run the same tests again.",
        )
    return found, BaselineKind.PREVIOUS
