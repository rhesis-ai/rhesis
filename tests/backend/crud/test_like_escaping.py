"""Unit tests for SQL LIKE wildcard escaping in annotation and explorer CRUD queries."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Query, Session

from rhesis.backend.app.crud.annotation import _annotations_query
from rhesis.backend.app.crud.explorer import get_tests_under_topic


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
    # "foo", since the random organization id is hex and can contain "50".
    like_params = [v for v in params.values() if isinstance(v, str) and "foo" in v]

    assert like_params == [expected_pattern, expected_pattern]
    assert sql.count("ESCAPE") >= 2


@pytest.mark.unit
def test_get_tests_under_topic_escapes_like_wildcards_in_topic_path():
    """Topic paths with %, _, or \\ must be escaped in the prefix LIKE while equality stays raw."""
    db = _CapturingSession()
    topic_path = r"Safety_100%\Sub"

    get_tests_under_topic(
        db=db,
        test_set_id=uuid.uuid4(),
        organization_id=str(uuid.uuid4()),
        topic_path=topic_path,
    )

    assert db.captured_query is not None
    sql, params = _compile_pg(db.captured_query)

    expected_like = r"Safety\_100\%\\Sub/%"
    assert topic_path in params.values()
    assert expected_like in params.values()
    assert "ESCAPE" in sql
