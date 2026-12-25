"""Unit tests for SQL LIKE wildcard escaping in annotation CRUD queries."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Query, Session

from rhesis.backend.app.crud.annotation import _annotations_query


class _CapturingQuery(Query):
    """Query subclass that records itself on .all() without hitting a DB."""

    def all(self):
        self.session.captured_query = self
        return []


class _CapturingSession(Session):
    """Session subclass using _CapturingQuery."""

    def __init__(self) -> None:
        super().__init__(query_cls=_CapturingQuery)
        self.captured_query: Query | None = None


def _compile_pg(query: Query) -> tuple[str, dict]:
    compiled = query.statement.compile(dialect=postgresql.dialect())
    return str(compiled), dict(compiled.params)


@pytest.mark.unit
def test_annotations_query_escapes_like_wildcards_in_search():
    """Search terms containing %, _, or \\ must be escaped in both ILIKE filters."""
    db = Session()
    qb = _annotations_query(
        db=db,
        organization_id=str(uuid.uuid4()),
        search=r"50%_foo\bar",
    )
    sql, params = _compile_pg(qb.build())

    expected_pattern = r"%50\%\_foo\\bar%"
    like_params = [v for v in params.values() if isinstance(v, str) and "50" in v]

    assert like_params == [expected_pattern, expected_pattern]
    assert sql.count("ESCAPE") >= 2
