"""Shared fixtures for the evaluation write-path tests."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests.backend.fixtures.rls import scope_to_project
from tests.backend.routes.test_annotations import _ensure_pass_fail_statuses, _project_scope
from tests.backend.routes.test_annotations_by_trace_id import _span


@pytest.fixture
def first_root(test_db, test_organization, authenticated_user, db_project):
    """A two-turn conversation's first root, with the session scoped to its project."""
    with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
        scope_to_project(test_db, db_project.id)
        trace_id = uuid.uuid4().hex
        start = datetime.now(timezone.utc)
        first = _span(db_project.id, test_organization.id, trace_id=trace_id, start=start)
        later = _span(
            db_project.id, test_organization.id, trace_id=trace_id, start=start + timedelta(1)
        )
        test_db.add_all([first, later])
        test_db.commit()
        yield first


@pytest.fixture
def statuses(test_db, test_organization, test_type_lookup, db_user):
    return _ensure_pass_fail_statuses(test_db, test_organization, test_type_lookup, db_user)
