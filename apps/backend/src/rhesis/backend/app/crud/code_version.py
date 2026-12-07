"""Rows stored once per fingerprint per project: code versions and agent surfaces."""

from typing import Any, Optional, Type, TypeVar, Union

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rhesis.backend.app.models.code_version import AgentSurface, CodeVersion

Fingerprinted = TypeVar("Fingerprinted", bound=Union[CodeVersion, AgentSurface])


def find_by_fingerprint(
    db: Session, model: Type[Fingerprinted], project_id: Any, fingerprint: str
) -> Optional[Fingerprinted]:
    return (
        db.query(model)
        .filter(
            model.project_id == project_id,
            model.fingerprint == fingerprint,
            model.deleted_at.is_(None),
        )
        .first()
    )


def insert_once(db: Session, row: Fingerprinted) -> Fingerprinted:
    """Insert *row*, or return the row another request stored with the same fingerprint first.

    A savepoint, so losing that race leaves the outer transaction usable. No commit.
    """
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        existing = find_by_fingerprint(db, type(row), row.project_id, row.fingerprint)
        if existing is None:
            raise
        return existing
    return row
