"""X-Rhesis-Session (what the hosted MCP server sends for the caller's current group): the
group's project becomes the request's, and what the request creates is recorded under it."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from starlette.requests import Request

from rhesis.backend.app import models
from rhesis.backend.app.auth.principal import REQUEST_STATE_API_TOKEN_PROJECT_ID
from rhesis.backend.app.constants import DevSessionStatus
from rhesis.backend.app.crud.dev_session import create_dev_session
from rhesis.backend.app.dependencies import session_project_context
from rhesis.backend.app.models.dev_session import DevSessionItem
from rhesis.backend.app.services.dev_session.scope import bind_dev_session
from tests.backend.dev_session.conftest import make_project, scoped, under_session, unique
from tests.backend.fixtures.rls import as_project
from tests.backend.fixtures.test_setup import create_test_user

pytestmark = pytest.mark.integration


def _request(**state) -> Request:
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": []})
    for key, value in state.items():
        setattr(request.state, key, value)
    return request


def _session(test_db, project, user_id, status=DevSessionStatus.ACTIVE):
    with as_project(test_db, project.id):
        session = create_dev_session(
            test_db,
            organization_id=project.organization_id,
            project_id=project.id,
            user_id=user_id,
            title="Refunds",
            branch="main",
            repo={"name": "agent", "key": None, "remote_url": None},
            status=status.value,
        )
    return session


@pytest.fixture
def member(test_db, test_organization):
    """A plain member of the org: not its owner, so membership is what lets them in."""
    return create_test_user(test_db, test_organization.id, f"{unique('dev')}@rhesis-test.com")


@pytest.fixture
def project(test_db, test_organization, member):
    return make_project(test_db, test_organization.id, member.id, unique("agent"))


class TestSessionHeader:
    def test_the_session_names_the_project(self, test_db, member, project):
        session = _session(test_db, project, member.id)
        request = _request()

        resolved = session_project_context(request, member, str(session.id), db=test_db)

        assert resolved == str(project.id)
        assert request.state.dev_session_id == str(session.id)

    def test_an_x_project_id_for_the_same_project_is_fine(self, test_db, member, project):
        session = _session(test_db, project, member.id)

        resolved = session_project_context(
            _request(), member, str(session.id), str(project.id).upper(), db=test_db
        )

        assert resolved == str(project.id)

    def test_an_x_project_id_for_another_project_is_403(
        self, test_db, test_organization, member, project
    ):
        other = make_project(test_db, test_organization.id, member.id, unique("other"))
        session = _session(test_db, project, member.id)

        with pytest.raises(HTTPException) as caught:
            session_project_context(_request(), member, str(session.id), str(other.id), db=test_db)

        assert caught.value.status_code == 403
        assert caught.value.detail["code"] == "session_project_mismatch"

    def test_a_token_bound_to_another_project_is_403(
        self, test_db, test_organization, member, project
    ):
        other = make_project(test_db, test_organization.id, member.id, unique("other"))
        session = _session(test_db, project, member.id)
        request = _request(**{REQUEST_STATE_API_TOKEN_PROJECT_ID: str(other.id)})

        with pytest.raises(HTTPException) as caught:
            session_project_context(request, member, str(session.id), db=test_db)

        assert caught.value.status_code == 403
        assert not hasattr(request.state, "dev_session_id")

    def test_someone_outside_the_project_cannot_find_it(
        self, test_db, test_organization, member, project
    ):
        session = _session(test_db, project, member.id)
        outsider = create_test_user(
            test_db, test_organization.id, f"{unique('out')}@rhesis-test.com"
        )

        with pytest.raises(HTTPException) as caught:
            session_project_context(_request(), outsider, str(session.id), db=test_db)

        assert caught.value.status_code == 404
        assert caught.value.detail["code"] == "session_not_found"

    def test_another_member_cannot_add_to_my_session(
        self, test_db, test_organization, member, project
    ):
        """Their rows would land in my discard otherwise."""
        session = _session(test_db, project, member.id)
        colleague = create_test_user(
            test_db, test_organization.id, f"{unique('peer')}@rhesis-test.com"
        )
        test_db.add(
            models.ProjectMembership(
                project_id=project.id, user_id=colleague.id, organization_id=test_organization.id
            )
        )
        test_db.flush()
        request = _request()

        with pytest.raises(HTTPException) as caught:
            session_project_context(request, colleague, str(session.id), db=test_db)

        assert caught.value.status_code == 403
        assert caught.value.detail["code"] == "not_session_owner"
        assert not hasattr(request.state, "dev_session_id")

    def test_an_ended_session_scopes_nothing(self, test_db, member, project):
        session = _session(test_db, project, member.id, DevSessionStatus.DISCARDED)

        with pytest.raises(HTTPException) as caught:
            session_project_context(_request(), member, str(session.id), db=test_db)

        assert caught.value.status_code == 409
        assert caught.value.detail["code"] == "session_ended"

    @pytest.mark.parametrize(
        "header", ["not-a-uuid", str(uuid.uuid4())], ids=["malformed", "unknown"]
    )
    def test_an_unknown_session_is_404(self, test_db, member, project, header):
        with pytest.raises(HTTPException) as caught:
            session_project_context(_request(), member, header, db=test_db)

        assert caught.value.status_code == 404


def _items(test_db, session_id) -> list[tuple[str, str]]:
    rows = test_db.execute(
        select(DevSessionItem.entity_type, DevSessionItem.role).where(
            DevSessionItem.dev_session_id == session_id
        )
    ).all()
    return sorted((entity_type, role) for entity_type, role in rows)


class TestItemCapture:
    @pytest.fixture
    def in_session(self, test_db, test_organization, member, project):
        session = _session(test_db, project, member.id)
        with scoped(test_db, test_organization.id, member.id, project.id):
            yield session

    def test_new_rows_of_the_captured_types_are_recorded(self, test_db, in_session):
        with under_session(test_db, in_session.id):
            test_set = models.TestSet(name="Refund scenarios")
            test_db.add_all(
                [test_set, models.Requirement(name="Refund once"), models.Tag(name="t")]
            )
            test_db.flush()
            test_set.name = "Renamed"  # an update is not a creation
            test_db.flush()

        assert _items(test_db, in_session.id) == [
            ("Requirement", "created"),
            ("Tag", "created"),
            ("TestSet", "created"),
        ]

    def test_items_carry_the_session_project(self, test_db, in_session, project):
        with under_session(test_db, in_session.id):
            test_db.add(models.TestSet(name="Refund scenarios"))
            test_db.flush()

        item = test_db.scalars(
            select(DevSessionItem).where(DevSessionItem.dev_session_id == in_session.id)
        ).one()
        assert item.project_id == project.id
        assert item.organization_id == project.organization_id

    def test_nothing_is_recorded_without_a_session(self, test_db, in_session):
        test_db.add(models.TestSet(name="Outside the session"))
        test_db.flush()

        assert _items(test_db, in_session.id) == []

    def test_the_request_session_is_bound_from_the_header(self, test_db):
        bind_dev_session(test_db, None)
        assert "_dev_session" not in test_db.info

        bind_dev_session(test_db, "abc")
        assert test_db.info.pop("_dev_session") == "abc"
