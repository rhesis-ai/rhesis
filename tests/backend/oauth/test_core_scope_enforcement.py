"""Token scopes are enforced in core, for every org, not only where EE RBAC is active."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest

from rhesis.backend.app.auth.oauth_scope import capabilities_for_oauth_scope
from rhesis.backend.app.auth.principal import AuthKind, Principal
from rhesis.backend.app.auth.rbac import (
    DefaultAuthorizationProvider,
    get_authorization_provider,
    set_authorization_provider,
)
from tests.backend.oauth.test_oauth import (
    LOCAL,
    _approve,
    _exchange,
    _session_headers,
    _signed_in,
)

READ = "test_set:read"
WRITE = "test_set:create"


def _principal(scopes) -> Principal:
    return Principal(
        user_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        kind=AuthKind.TOKEN if scopes is not None else AuthKind.SESSION,
        scopes=scopes,
    )


@pytest.fixture
def owner(monkeypatch):
    """The provider sees an org owner, who passes every check before scopes."""
    monkeypatch.setattr(DefaultAuthorizationProvider, "_is_org_owner", lambda *_: True)
    return DefaultAuthorizationProvider()


class TestDefaultProvider:
    def test_a_read_token_is_refused_a_write_even_for_the_owner(self, owner):
        principal = _principal(capabilities_for_oauth_scope("read"))
        assert owner.is_authorized(principal, READ, project_id=None, db=MagicMock())
        assert not owner.is_authorized(principal, WRITE, project_id=None, db=MagicMock())

    def test_unscoped_tokens_and_sessions_are_unaffected(self, owner):
        for principal in (_principal(None), _principal(capabilities_for_oauth_scope("full"))):
            assert owner.is_authorized(principal, WRITE, project_id=None, db=MagicMock())

    def test_effective_permissions_are_intersected(self, owner):
        principal = _principal(frozenset({READ}))
        assert owner.get_effective_permissions(principal, project_id=None, db=MagicMock()) == {READ}
        everything = owner.get_effective_permissions(_principal(None), project_id=None, db=None)
        assert WRITE in everything

    def test_an_empty_scope_set_grants_nothing(self, owner):
        assert not owner.is_authorized(
            _principal(frozenset()), READ, project_id=None, db=MagicMock()
        )


@pytest.fixture
def community():
    """Authorize as an org without EE RBAC does."""
    previous = get_authorization_provider()
    set_authorization_provider(DefaultAuthorizationProvider())
    yield
    set_authorization_provider(previous)


class TestOverHttp:
    def test_read_token_reads_but_cannot_write(self, client, issuer, redis, person, community):
        code, verifier, params = _approve(client, person, scope="read")
        token = _exchange(client, code, verifier, params).json()["access_token"]
        auth = {"Authorization": f"Bearer {token}"}
        assert client.get("/projects/", headers=auth).status_code == 200
        created = client.post("/projects/", json={"name": "nope"}, headers=auth)
        assert created.status_code == 403

    def test_full_token_and_person_can_write(self, client, issuer, redis, person, community):
        token = _signed_in(client, person)["access_token"]
        for auth in ({"Authorization": f"Bearer {token}"}, _session_headers(person)):
            response = client.post(
                "/projects/", json={"name": f"p-{uuid.uuid4().hex[:6]}"}, headers=auth
            )
            assert response.status_code == 200, response.text

    def test_cloud_link_key_only_reaches_model_routes(
        self, client, issuer, redis, person, community
    ):
        code, verifier, params = _approve(
            client,
            person,
            client_id=LOCAL,
            redirect_uri="http://localhost:8080/platform/cloud_link/callback",
        )
        key = _exchange(client, code, verifier, params).json()["access_token"]
        auth = {"Authorization": f"Bearer {key}"}
        assert client.get("/users/settings", headers=auth).status_code == 200
        # Refused before scopes are looked at: the key only works on its own routes.
        assert client.get("/projects/", headers=auth).status_code == 401
        assert client.get("/test_sets/", headers=auth).status_code == 401
        assert client.post("/tokens/", json={"name": "x"}, headers=auth).status_code == 401


def test_the_cloud_link_allowlist_covers_the_model_routes():
    from types import SimpleNamespace

    from rhesis.backend.app.auth.constants import LOCAL_INSTANCE_ISSUED_FOR
    from rhesis.backend.app.auth.user_utils import _route_allowed_for_key

    def request(method, path):
        return SimpleNamespace(method=method, url=SimpleNamespace(path=path))

    for path in ("/services/generate/content", "/services/generate/embedding"):
        assert _route_allowed_for_key(request("POST", path), LOCAL_INSTANCE_ISSUED_FOR)
    assert not _route_allowed_for_key(
        request("POST", "/services/generate/tests"), LOCAL_INSTANCE_ISSUED_FOR
    )
    # A websocket's stand-in request has no URL: refused.
    assert not _route_allowed_for_key(SimpleNamespace(), LOCAL_INSTANCE_ISSUED_FOR)
    assert _route_allowed_for_key(request("GET", "/projects/"), None)
