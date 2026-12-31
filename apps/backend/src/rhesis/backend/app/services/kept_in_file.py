"""Test sets kept in a repository's file are read-only on Rhesis.

This starts once the default branch has the file: before that nobody else can see it, and a
pull that was given up must not lock the test set. It covers the test set, the file's tests and
the metrics the file defines. Of a requirement the file defines, it covers the name, the
description and the metrics the file gives it. Runs, tags, comments and annotations stay open,
and so does deleting the whole test set, which is how one goes away after its file does.
"""

from typing import Any, Dict, Iterable, List, Optional, Sequence, Union
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import FileTestSetError
from rhesis.backend.app.crud import metric as metric_crud
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.services.test_set import REQUIREMENTS_KEY, requirement_metric_ids


def attach_kept_in_file(
    db: Session, rows: Sequence[Union[models.Test, models.Metric]], organization_id: str
) -> Sequence[Union[models.Test, models.Metric]]:
    """Set ``kept_in_file`` on tests, or on metrics, for their detail schemas to read."""
    tests = [row.id for row in rows if isinstance(row, models.Test) and row.file_test_set_id]
    metrics = [row.id for row in rows if isinstance(row, models.Metric) and row.content_hash]
    files: Dict[UUID, Dict[str, Any]] = {}
    if tests:
        files |= test_crud.get_files_of_tests(db, organization_id, test_ids=tests)
    if metrics:
        files |= _files_of_metrics(db, organization_id, metrics)
    for row in rows:
        row.kept_in_file = files.get(row.id)
    return rows


def _files_of_metrics(
    db: Session, organization_id: str, metric_ids: List[UUID]
) -> Dict[UUID, Dict[str, Any]]:
    files = metric_crud.get_files_of_metrics(db, organization_id, metric_ids)
    if len(files) < len(metric_ids):  # one given to a requirement is not linked to the test set
        given = {
            metric_id: file
            for file in reversed(_files_with_requirements(db, organization_id))
            for metric_id in requirement_metric_ids(file)
        }
        files = {i: given[str(i)] for i in metric_ids if str(i) in given} | files
    return files


def _files_with_requirements(db: Session, organization_id: str) -> List[Dict[str, Any]]:
    """Without test sets pushed from code: there is no file to name."""
    sources = test_set_crud.get_files_with_requirements(db, organization_id)
    return [source for source in sources if source.get("path")]


def attach_file_of_requirements(
    db: Session, requirements: Sequence[models.Requirement], organization_id: str
) -> None:
    """Set ``kept_in_file`` and ``file_metric_ids`` for the response schemas to read."""
    files = _files_with_requirements(db, organization_id) if requirements else []
    for requirement in requirements:
        defining = [f for f in files if str(requirement.id) in f[REQUIREMENTS_KEY]]
        requirement.kept_in_file = defining[0] if defining else None
        requirement.file_metric_ids = list(
            {i for file in defining for i in file[REQUIREMENTS_KEY][str(requirement.id)]}
        )


def refuse_requirement_edit(
    db: Session, requirement: models.Requirement, changes: Dict[str, Any], organization_id: str
) -> None:
    """The rest, such as its impact, is no file's. A form sends the unchanged fields too."""
    wording = {f: value for f, value in changes.items() if f in ("name", "description")}
    if any((value or "") != (getattr(requirement, f) or "") for f, value in wording.items()):
        if file := _file_of_requirement(db, requirement.id, organization_id):
            raise _refusal(f"The wording of requirement {requirement.name!r} is", file)


def refuse_requirement_delete(
    db: Session, requirement: models.Requirement, organization_id: str
) -> None:
    if file := _file_of_requirement(db, requirement.id, organization_id):
        raise _refusal(f"Requirement {requirement.name!r} is", file)


def refuse_requirement_metric_removal(
    db: Session, requirement_id: UUID, metric_id: UUID, organization_id: str
) -> None:
    if file := _file_of_requirement(db, requirement_id, organization_id, metric_id):
        raise _refusal("What judges this requirement is", file)


def _file_of_requirement(
    db: Session, requirement_id: UUID, organization_id: str, metric_id: Optional[UUID] = None
) -> Optional[Dict[str, Any]]:
    """The file that defines the requirement, or that gives it this metric."""
    for file in _files_with_requirements(db, organization_id):
        metrics = file[REQUIREMENTS_KEY].get(str(requirement_id))
        if metrics is not None and (metric_id is None or str(metric_id) in metrics):
            return file
    return None


def refuse_test_set_edit(db: Session, test_set_id: UUID, organization_id: str) -> None:
    kept = test_set_crud.get_test_set_file(db, organization_id, test_set_id)
    if kept is not None:
        name, file = kept
        raise _refusal(f"Test set {name!r} is", file)


def refuse_test_edit(db: Session, test_ids: Iterable[UUID], organization_id: str) -> None:
    files = test_crud.get_files_of_tests(db, organization_id, test_ids=list(test_ids))
    _refuse_tests(files)


def refuse_prompt_edit(db: Session, prompt_id: UUID, organization_id: str) -> None:
    """A test's words are its prompt's, which has routes of its own."""
    _refuse_tests(test_crud.get_files_of_tests(db, organization_id, prompt_id=prompt_id))


def refuse_metric_edit(db: Session, metric: models.Metric, organization_id: str) -> None:
    if metric.content_hash is None:
        return
    files = _files_of_metrics(db, organization_id, [metric.id])
    if files:
        raise _refusal(f"Metric {metric.name!r} is", files[metric.id])


def _refuse_tests(files: Dict[UUID, Dict[str, Any]]) -> None:
    if len(files) == 1:
        raise _refusal("This test is", *files.values())
    if files:
        raise _refusal(f"{len(files)} of these tests are", *files.values())


def _refusal(what_is: str, *files: Dict[str, Any]) -> HTTPException:
    paths = sorted({file["path"] for file in files})
    named = ", ".join(paths[:3]) + (f" and {len(paths) - 3} more files" if paths[3:] else "")
    repos = {file.get("repo") for file in files}
    where = f"{named} in {repos.pop()}" if len(repos) == 1 and None not in repos else named
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": FileTestSetError.KEPT_IN_FILE.value,
            "message": f"{what_is} kept in {where} and can't be changed on Rhesis.",
            "fix": f"Change {named} in the repository instead. Rhesis shows the change once the "
            "default branch has it.",
        },
    )
