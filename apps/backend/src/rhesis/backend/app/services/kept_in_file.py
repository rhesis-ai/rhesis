"""Test sets kept in a repository's file are read-only on Rhesis.

This starts once the default branch has the file: before that nobody else can see it, and a
pull that was given up must not lock the test set. It covers the test set, the file's tests and
the metrics the file defines. Runs, tags, comments and annotations stay open, and so does
deleting the whole test set, which is how one goes away after its file does.
"""

from typing import Any, Dict, Iterable, Sequence, Union
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import FileTestSetError
from rhesis.backend.app.crud import metric as metric_crud
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud import test_set as test_set_crud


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
        files |= metric_crud.get_files_of_metrics(db, organization_id, metrics)
    for row in rows:
        row.kept_in_file = files.get(row.id)
    return rows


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
    files = metric_crud.get_files_of_metrics(db, organization_id, [metric.id])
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
