"""The organization routes only reach the caller's own organization.

Runs as the superuser so RLS cannot narrow the rows; the app check has to.
"""

import uuid
from unittest.mock import MagicMock

import pytest
from fastapi import BackgroundTasks, HTTPException, Response
from sqlalchemy import text

from rhesis.backend.app import schemas
from rhesis.backend.app.routers.organization import (
    initialize_organization_data,
    read_organization,
    read_organizations,
    rollback_organization_data,
    update_organization,
)

pytestmark = [pytest.mark.security]


def _create_org(db) -> uuid.UUID:
    org_id = uuid.uuid4()
    db.execute(
        text("INSERT INTO organization (id, name, is_active) VALUES (:id, :name, true)"),
        {"id": str(org_id), "name": f"ScopeOrg-{org_id.hex[:8]}"},
    )
    db.flush()
    return org_id


@pytest.fixture
def orgs(admin_test_db):
    own, other = _create_org(admin_test_db), _create_org(admin_test_db)
    user = MagicMock(id=uuid.uuid4(), organization_id=own)
    return {
        "db": admin_test_db,
        "own": own,
        "other": other,
        "user": user,
        "tenant": (str(own), str(user.id)),
    }


def test_list_returns_only_the_callers_organization(orgs):
    response = Response()

    rows = read_organizations(
        response=response,
        limit=100,
        filter=None,
        db=orgs["db"],
        tenant_context=orgs["tenant"],
        current_user=orgs["user"],
    )

    assert [row.id for row in rows] == [orgs["own"]]
    assert response.headers["X-Total-Count"] == "1"


def test_read_by_id_finds_own_and_not_another(orgs):
    common = {"db": orgs["db"], "tenant_context": orgs["tenant"], "current_user": orgs["user"]}

    assert read_organization(organization_id=orgs["own"], **common).id == orgs["own"]
    with pytest.raises(HTTPException) as exc:
        read_organization(organization_id=orgs["other"], **common)
    assert exc.value.status_code == 404


def test_update_does_not_reach_another_organization(orgs):
    with pytest.raises(HTTPException) as exc:
        update_organization(
            organization_id=orgs["other"],
            organization=schemas.OrganizationUpdate(display_name="Renamed"),
            db=orgs["db"],
            tenant_context=orgs["tenant"],
            current_user=orgs["user"],
        )

    assert exc.value.status_code == 404
    name = orgs["db"].execute(
        text("SELECT display_name FROM organization WHERE id = :id"), {"id": str(orgs["other"])}
    )
    assert name.scalar() is None


@pytest.mark.parametrize("route", [initialize_organization_data, rollback_organization_data])
def test_onboarding_routes_do_not_reach_another_organization(orgs, route):
    kwargs = (
        {"background_tasks": BackgroundTasks()} if route is initialize_organization_data else {}
    )

    with pytest.raises(HTTPException) as exc:
        route(
            organization_id=orgs["other"],
            db=orgs["db"],
            tenant_context=orgs["tenant"],
            current_user=orgs["user"],
            **kwargs,
        )

    assert exc.value.status_code == 404
