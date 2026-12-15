"""Fixes from the Phase B security review of browser sign-in."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from rhesis.backend.app.auth import oauth_clients
from rhesis.backend.app.auth.oauth_clients import OAuthClientError, _client_from_document
from rhesis.backend.app.auth.token_utils import create_session_token
from rhesis.backend.app.models.token import Token
from tests.backend.fixtures.fake_redis import fake_redis_manager
from tests.backend.oauth.test_oauth import (
    LOCAL,
    _approve,
    _authorize_params,
    _claims,
    _exchange,
    _session_headers,
    _signed_in,
    _whoami,
)

THIRD_PARTY = "https://agent.example/oauth/client.json"


# ---------------------------------------------------------------------------
# 1. Redirect URI schemes


@pytest.mark.parametrize(
    "uri",
    [
        "javascript:alert(1)",
        "JavaScript://agent.example/%0aalert(1)",
        "data:text/html,hi",
        "cursor://anysphere.cursor/oauth",
        "http://agent.example/cb",
        "https://agent.example/cb#x",
        "https:///nohost",
        "https://agent.example/cb\n",
    ],
)
def test_documents_with_unsafe_redirects_are_refused(uri):
    document = {"client_id": THIRD_PARTY, "redirect_uris": ["https://agent.example/cb", uri]}
    with pytest.raises(OAuthClientError):
        _client_from_document(THIRD_PARTY, document)


@pytest.mark.parametrize(
    "uri", ["https://agent.example/cb", "http://127.0.0.1/cb", "http://localhost/cb"]
)
def test_documents_with_safe_redirects_are_read(uri):
    client = _client_from_document(THIRD_PARTY, {"client_id": THIRD_PARTY, "redirect_uris": [uri]})
    assert client.redirect_uris == (uri,)


@pytest.fixture
def third_party(monkeypatch):
    oauth_clients._cache.clear()

    async def fetch(_client_id):
        return {"client_id": THIRD_PARTY, "redirect_uris": ["http://localhost/callback"]}

    monkeypatch.setattr(oauth_clients, "_fetch_document", fetch)
    yield
    oauth_clients._cache.clear()


def test_third_party_errors_are_not_auto_redirects(client, issuer, person, third_party):
    params, _ = _authorize_params(
        client_id=THIRD_PARTY, redirect_uri="http://localhost:9/callback", scope="admin"
    )
    body = client.post(
        "/oauth/authorize/preview", json=params, headers=_session_headers(person)
    ).json()
    assert body["first_party"] is False
    assert body["error"] == "invalid_scope"
    assert body["redirect_to"].startswith("http://localhost:9/callback?")


def test_first_party_errors_say_so(client, issuer, person):
    params, _ = _authorize_params(scope="admin")
    body = client.post(
        "/oauth/authorize/preview", json=params, headers=_session_headers(person)
    ).json()
    assert body["first_party"] is True


def test_preview_names_the_document_host(client, issuer, person, third_party):
    params, _ = _authorize_params(client_id=THIRD_PARTY, redirect_uri="http://localhost:9/callback")
    body = client.post(
        "/oauth/authorize/preview", json=params, headers=_session_headers(person)
    ).json()
    assert body["client"]["host"] == "agent.example"


# ---------------------------------------------------------------------------
# 2. The local-instance key expires and replaces the previous one


def test_a_new_cloud_link_replaces_the_old_key(client, issuer, redis, person, test_db):
    redirect = "http://localhost:8080/platform/cloud_link/callback"
    keys = []
    for _ in range(2):
        code, verifier, params = _approve(client, person, client_id=LOCAL, redirect_uri=redirect)
        keys.append(_exchange(client, code, verifier, params).json()["access_token"])
    live = (
        test_db.query(Token)
        .filter(Token.user_id == person.id, Token.issued_for == "local_instance")
        .all()
    )
    assert len(live) == 1
    assert live[0].expires_at is not None
    assert live[0].expires_at > datetime.now(timezone.utc)
    assert _whoami_settings(client, keys[0]) == 401
    assert _whoami_settings(client, keys[1]) == 200


# ---------------------------------------------------------------------------
# 3. The token endpoint is limited per address only; one client id is shared by every
#    user of an agent, so a per-client bucket either never triggers or locks them all out.


def test_token_endpoint_has_no_per_client_bucket():
    from rhesis.backend.app.routers import oauth as oauth_router

    assert not hasattr(oauth_router, "hit_post_parse_limit")


# ---------------------------------------------------------------------------
# Gap 2: the cloud-link key reaches only what a local instance needs


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/services/generate/tests"),
        ("POST", "/services/generate/test_pipeline"),
        ("POST", "/services/mcp/query"),
        ("GET", "/users/"),
        ("POST", "/mcp/"),
    ],
)
def test_cloud_link_key_is_refused_beyond_its_routes(client, issuer, redis, person, method, path):
    code, verifier, params = _approve(
        client,
        person,
        client_id=LOCAL,
        redirect_uri="http://localhost:8080/platform/cloud_link/callback",
    )
    key = _exchange(client, code, verifier, params).json()["access_token"]
    response = client.request(method, path, json={}, headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 401


def test_cloud_link_key_reaches_the_key_check(client, issuer, redis, person):
    code, verifier, params = _approve(
        client,
        person,
        client_id=LOCAL,
        redirect_uri="http://localhost:8080/platform/cloud_link/callback",
    )
    key = _exchange(client, code, verifier, params).json()["access_token"]
    assert _whoami_settings(client, key) == 200


def _whoami_settings(client, key) -> int:
    return client.get("/users/settings", headers={"Authorization": f"Bearer {key}"}).status_code


# ---------------------------------------------------------------------------
# 4. Signed-in apps can't mint keys that outlive them


def test_signed_in_apps_cannot_create_api_keys(client, issuer, redis, person):
    tokens = _signed_in(client, person)
    response = client.post(
        "/tokens/",
        json={"name": "sneaky"},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert response.status_code == 403


@pytest.mark.parametrize(
    "path",
    [
        "/organizations/{org}/auth-clients",
        "/organizations/{org}/auth-clients/00000000-0000-4000-8000-000000000001/rotate",
    ],
)
def test_signed_in_apps_cannot_make_api_client_secrets(client, issuer, redis, person, path):
    """An EE client secret would outlive revoking the app's sign-in."""
    tokens = _signed_in(client, person)
    response = client.post(
        path.format(org=person.organization_id),
        json={"name": "sneaky", "expected_subject_azp": "x", "expected_subject_audience": "y"},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert response.status_code == 403
    assert "cannot create API keys" in response.json()["detail"]


def test_an_enrolled_agent_key_dies_with_its_grant(client, issuer, person, test_db, monkeypatch):
    from contextlib import contextmanager

    from rhesis.backend.app import dependencies

    @contextmanager
    def _same_session(*_args, **_kwargs):
        yield test_db

    monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _same_session)
    with fake_redis_manager():
        tokens = _signed_in(client, person)
        auth = {"Authorization": f"Bearer {tokens['access_token']}"}
        project = client.post(
            "/projects/", json={"name": f"agent-{uuid.uuid4().hex[:6]}"}, headers=auth
        ).json()
        code = client.post(
            "/connector/enrollments", headers={**auth, "X-Project-Id": project["id"]}
        ).json()["code"]
        key = client.post("/connector/enrollments/redeem", json={"code": code}).json()["api_key"]
    grant_id = _claims(tokens["access_token"])["grant"]
    row = test_db.query(Token).filter(Token.issued_for == f"oauth:{grant_id}").one()
    assert row.project_id is not None
    assert _whoami(client, key).status_code == 200

    response = client.delete(f"/oauth/grants/{grant_id}", headers=_session_headers(person))
    assert response.status_code == 204
    assert _whoami(client, key).status_code == 401


def test_an_enrolled_key_cannot_mint_a_key_that_outlives_the_grant(
    client, issuer, person, test_db, monkeypatch
):
    from contextlib import contextmanager

    from rhesis.backend.app import dependencies

    @contextmanager
    def _same_session(*_args, **_kwargs):
        yield test_db

    monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _same_session)
    with fake_redis_manager():
        tokens = _signed_in(client, person)
        auth = {"Authorization": f"Bearer {tokens['access_token']}"}
        project = client.post(
            "/projects/", json={"name": f"agent-{uuid.uuid4().hex[:6]}"}, headers=auth
        ).json()
        code = client.post(
            "/connector/enrollments", headers={**auth, "X-Project-Id": project["id"]}
        ).json()["code"]
        k1 = client.post("/connector/enrollments/redeem", json={"code": code}).json()["api_key"]
        k1_auth = {"Authorization": f"Bearer {k1}"}

        minted = client.post("/tokens/", json={"name": "k2"}, headers=k1_auth)
        enrolled = client.post(
            "/connector/enrollments", headers={**k1_auth, "X-Project-Id": project["id"]}
        )

    assert minted.status_code == 403, minted.text
    assert enrolled.status_code == 403, enrolled.text
    row = test_db.query(Token).filter(Token.issued_for.like("oauth:%")).one()
    assert "token:create" not in row.scopes


def test_a_key_minted_by_an_app_enrolled_key_carries_its_grant():
    """Should an app-enrolled key ever hold token:create, its children still die with the
    grant."""
    from starlette.requests import Request

    from rhesis.backend.app.auth.user_utils import (
        REQUEST_STATE_API_TOKEN_ISSUED_FOR,
        revoking_grant,
    )

    request = Request({"type": "http", "method": "POST", "path": "/", "headers": []})
    grant = str(uuid.uuid4())
    setattr(request.state, REQUEST_STATE_API_TOKEN_ISSUED_FOR, f"oauth:{grant}")
    assert revoking_grant(request) == grant
    setattr(request.state, REQUEST_STATE_API_TOKEN_ISSUED_FOR, "local-instance")
    assert revoking_grant(request) is None


# ---------------------------------------------------------------------------
# 6. An app's token can't sign the person out everywhere


def test_logout_with_an_app_token_signs_nobody_out(client, issuer, redis, person):
    tokens = _signed_in(client, person)
    web_session = create_session_token(person)
    client.get("/auth/logout", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert _whoami(client, web_session).status_code == 200
    assert _whoami(client, tokens["access_token"]).status_code == 200
