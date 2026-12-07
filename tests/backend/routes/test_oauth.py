"""Browser sign-in: the OAuth 2.1 authorization server (discovery, consent, tokens, revocation).

Security cases first: token audience, scope, revocation, PKCE, code replay, redirect
URI checks, and that only a person signed in to the app can approve a grant.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest

from rhesis.backend.app.auth.oauth_clients import CLI_CLIENT_PATH, LOCAL_INSTANCE_CLIENT_PATH
from rhesis.backend.app.auth.pkce import generate_pkce
from rhesis.backend.app.auth.token_utils import (
    RHESIS_TOKEN_AUDIENCE,
    create_session_token,
    get_jwt_algorithm,
    get_secret_key,
)
from rhesis.backend.app.config.settings import get_auth_settings
from rhesis.backend.app.models.oauth_grant import OAuthGrant
from rhesis.backend.app.models.refresh_token import RefreshToken
from rhesis.backend.app.models.token import Token
from tests.backend.fixtures.fake_redis import fake_redis_manager
from tests.backend.fixtures.test_setup import create_test_organization_and_user

ISSUER = "http://testserver"
CLI = f"{ISSUER}{CLI_CLIENT_PATH}"
LOCAL = f"{ISSUER}{LOCAL_INSTANCE_CLIENT_PATH}"
REDIRECT = "http://127.0.0.1:53682/callback"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


@pytest.fixture
def issuer(monkeypatch):
    monkeypatch.setattr(get_auth_settings(), "public_api_url", ISSUER)
    return ISSUER


@pytest.fixture
def redis():
    with fake_redis_manager() as fake:
        yield fake


@pytest.fixture
def person(test_db):
    """A user signed in to the app (a session JWT with no azp), with their own org."""
    suffix = uuid.uuid4().hex[:8]
    _, user, _ = create_test_organization_and_user(
        test_db, f"OAuth Org {suffix}", f"oauth_{suffix}@rhesis-test.com", "OAuth User"
    )
    test_db.commit()
    return user


def _session_headers(user) -> dict:
    return {"Authorization": f"Bearer {create_session_token(user)}"}


def _authorize_params(client_id=CLI, redirect_uri=REDIRECT, **extra) -> tuple[dict, str]:
    verifier, challenge = generate_pkce()
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz",
        **extra,
    }
    return params, verifier


def _approve(client, user, **extra) -> tuple[str, str, dict]:
    params, verifier = _authorize_params(**extra)
    response = client.post(
        "/oauth/authorize/decision",
        json={**params, "approve": True},
        headers=_session_headers(user),
    )
    assert response.status_code == 200, response.text
    query = parse_qs(urlsplit(response.json()["redirect_to"]).query)
    return query["code"][0], verifier, params


def _exchange(client, code, verifier, params, **overrides):
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": params["redirect_uri"],
        "client_id": params["client_id"],
        "code_verifier": verifier,
        **overrides,
    }
    return client.post("/oauth/token", data=form, headers=FORM)


def _signed_in(client, user) -> dict:
    code, verifier, params = _approve(client, user)
    response = _exchange(client, code, verifier, params)
    assert response.status_code == 200, response.text
    return response.json()


def _claims(token: str) -> dict:
    return jwt.decode(
        token,
        get_secret_key(),
        algorithms=[get_jwt_algorithm()],
        options={"verify_aud": False},
    )


def _whoami(client, access_token: str):
    return client.get("/tokens/current", headers={"Authorization": f"Bearer {access_token}"})


# ---------------------------------------------------------------------------
# Discovery and the MCP challenge


class TestDiscovery:
    def test_not_configured_on_a_public_host_is_not_found(self, client):
        assert client.get("/.well-known/oauth-authorization-server").status_code == 404
        assert client.post("/oauth/token", data={}, headers=FORM).status_code == 404

    def test_loopback_request_uses_its_own_origin(self, client):
        response = client.get(
            "/.well-known/oauth-authorization-server", headers={"host": "localhost:8080"}
        )
        assert response.status_code == 200
        assert response.json()["issuer"] == "http://localhost:8080"

    def test_authorization_server_metadata(self, client, issuer):
        body = client.get("/.well-known/oauth-authorization-server").json()
        assert body["issuer"] == ISSUER
        assert body["token_endpoint"] == f"{ISSUER}/oauth/token"
        assert body["authorization_endpoint"].endswith("/oauth/authorize")
        assert body["code_challenge_methods_supported"] == ["S256"]
        assert body["token_endpoint_auth_methods_supported"] == ["none"]
        assert body["client_id_metadata_document_supported"] is True

    @pytest.mark.parametrize(
        "path",
        ["/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"],
    )
    def test_protected_resource_metadata(self, client, issuer, path):
        body = client.get(path).json()
        assert body["resource"] == f"{ISSUER}/mcp"
        assert body["authorization_servers"] == [ISSUER]

    def test_first_party_client_documents(self, client, issuer):
        cli = client.get(CLI_CLIENT_PATH).json()
        assert cli["client_id"] == CLI
        assert cli["token_endpoint_auth_method"] == "none"
        local = client.get(LOCAL_INSTANCE_CLIENT_PATH).json()
        assert all(u.endswith("/platform/cloud_link/callback") for u in local["redirect_uris"])

    @pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
    def test_mcp_401_carries_the_challenge_and_never_redirects(self, client, issuer, path):
        response = client.post(path, json={}, follow_redirects=False)
        assert response.status_code == 401
        challenge = response.headers["www-authenticate"]
        assert f'resource_metadata="{ISSUER}/.well-known/oauth-protected-resource/mcp"' in (
            challenge
        )
        assert 'scope="full"' in challenge


# ---------------------------------------------------------------------------
# Consent


class TestConsent:
    def test_preview_names_the_client_and_scopes(self, client, issuer, person):
        params, _ = _authorize_params()
        response = client.post(
            "/oauth/authorize/preview", json=params, headers=_session_headers(person)
        )
        assert response.status_code == 200
        body = response.json()
        assert body["client"] == {
            "id": CLI,
            "name": "Rhesis CLI",
            "uri": "https://docs.rhesis.ai",
            "first_party": True,
        }
        assert body["scopes"] == ["full"]

    def test_preview_needs_a_signed_in_person(self, client, issuer):
        params, _ = _authorize_params()
        assert client.post("/oauth/authorize/preview", json=params).status_code == 401

    @pytest.mark.parametrize(
        "redirect_uri",
        [
            "https://evil.example/callback",
            "http://127.0.0.1:53682/other",
            "http://127.0.0.1:53682/callback#frag",
            "http://evil.example:53682/callback",
            "http://user:pw@127.0.0.1:1/callback",
        ],
    )
    def test_unregistered_redirect_is_shown_never_redirected(
        self, client, issuer, person, redirect_uri
    ):
        params, _ = _authorize_params(redirect_uri=redirect_uri)
        response = client.post(
            "/oauth/authorize/preview", json=params, headers=_session_headers(person)
        )
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_request"
        assert "redirect_to" not in response.json()

    def test_loopback_redirect_may_use_any_port(self, client, issuer, person):
        params, _ = _authorize_params(redirect_uri="http://127.0.0.1:1/callback")
        response = client.post(
            "/oauth/authorize/preview", json=params, headers=_session_headers(person)
        )
        assert response.status_code == 200

    @pytest.mark.parametrize(
        ("extra", "error"),
        [
            ({"code_challenge_method": "plain"}, "invalid_request"),
            ({"code_challenge": "short"}, "invalid_request"),
            ({"response_type": "token"}, "unsupported_response_type"),
            ({"scope": "admin"}, "invalid_scope"),
            ({"scope": "models"}, "invalid_scope"),
            ({"resource": "https://other.example/mcp"}, "invalid_target"),
        ],
    )
    def test_bad_request_goes_back_to_the_client(self, client, issuer, person, extra, error):
        params, _ = _authorize_params(**extra)
        response = client.post(
            "/oauth/authorize/preview", json=params, headers=_session_headers(person)
        )
        query = parse_qs(urlsplit(response.json()["redirect_to"]).query)
        assert query["error"] == [error]
        assert query["state"] == ["xyz"]
        assert query["iss"] == [ISSUER]

    def test_cancel_sends_access_denied(self, client, issuer, person, redis):
        params, _ = _authorize_params()
        response = client.post(
            "/oauth/authorize/decision",
            json={**params, "approve": False},
            headers=_session_headers(person),
        )
        query = parse_qs(urlsplit(response.json()["redirect_to"]).query)
        assert query["error"] == ["access_denied"]
        assert redis.data == {}

    def test_decision_refuses_api_keys(self, client, issuer, redis, person, test_db):
        _, _, token = create_test_organization_and_user(
            test_db, f"Key Org {uuid.uuid4().hex[:6]}", f"k_{uuid.uuid4().hex[:6]}@rhesis-test.com"
        )
        params, _ = _authorize_params()
        response = client.post(
            "/oauth/authorize/decision",
            json={**params, "approve": True},
            headers={"Authorization": f"Bearer {token.token}"},
        )
        assert response.status_code == 403

    def test_decision_refuses_oauth_tokens(self, client, issuer, redis, person):
        """A read-only sign-in can't approve itself a full one."""
        tokens = _signed_in(client, person)
        params, _ = _authorize_params()
        response = client.post(
            "/oauth/authorize/decision",
            json={**params, "approve": True},
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        assert response.status_code == 403

    def test_decision_needs_json(self, client, issuer, redis, person):
        params, _ = _authorize_params()
        response = client.post(
            "/oauth/authorize/decision",
            data={**params, "approve": "true"},
            headers=_session_headers(person),
        )
        assert response.status_code in (415, 422)


# ---------------------------------------------------------------------------
# Token endpoint


class TestTokens:
    def test_access_token_carries_azp_aud_epoch_and_grant(
        self, client, issuer, redis, person, test_db
    ):
        tokens = _signed_in(client, person)
        claims = _claims(tokens["access_token"])
        assert claims["azp"] == CLI
        assert claims["aud"] == RHESIS_TOKEN_AUDIENCE
        assert claims["scope"] == "full"
        assert "epoch" in claims and "jti" in claims
        grant = test_db.query(OAuthGrant).filter(OAuthGrant.id == claims["grant"]).one()
        assert grant.user_id == person.id
        assert tokens["token_type"] == "Bearer" and tokens["refresh_token"]
        assert _whoami(client, tokens["access_token"]).json()["user_email"] == person.email

    def test_responses_are_not_cached(self, client, issuer, redis, person):
        code, verifier, params = _approve(client, person)
        response = _exchange(client, code, verifier, params)
        assert response.headers["cache-control"] == "no-store"

    def test_code_is_one_use(self, client, issuer, redis, person):
        code, verifier, params = _approve(client, person)
        assert _exchange(client, code, verifier, params).status_code == 200
        replay = _exchange(client, code, verifier, params)
        assert replay.status_code == 400
        assert replay.json() == {"error": "invalid_grant"}

    @pytest.mark.parametrize(
        "override",
        [
            {"code_verifier": "x" * 64},
            {"redirect_uri": "http://127.0.0.1:9/callback"},
            {"client_id": f"{ISSUER}{LOCAL_INSTANCE_CLIENT_PATH}"},
            {"resource": "https://other.example/mcp"},
        ],
    )
    def test_mismatch_spends_the_code(self, client, issuer, redis, person, override):
        code, verifier, params = _approve(client, person)
        assert _exchange(client, code, verifier, params, **override).status_code == 400
        # A wrong attempt burns the code, so a stolen code can't be retried.
        assert _exchange(client, code, verifier, params).status_code == 400

    def test_form_rules(self, client, issuer, redis):
        assert client.post("/oauth/token", json={"grant_type": "x"}).json() == {
            "error": "invalid_request"
        }
        secret = client.post(
            "/oauth/token", data={"grant_type": "refresh_token", "client_secret": "s"}, headers=FORM
        )
        assert secret.status_code == 401 and secret.json() == {"error": "invalid_client"}
        repeated = client.post("/oauth/token", content="grant_type=a&grant_type=b", headers=FORM)
        assert repeated.json() == {"error": "invalid_request"}
        unknown = client.post("/oauth/token", data={"grant_type": "password"}, headers=FORM)
        assert unknown.json() == {"error": "unsupported_grant_type"}

    def test_store_down_is_temporarily_unavailable(self, client, issuer, person):
        with fake_redis_manager(available=False):
            params, verifier = _authorize_params()
            response = _exchange(client, "code", verifier, params)
        assert response.status_code == 503
        assert response.json() == {"error": "temporarily_unavailable"}

    def test_refresh_rotates_and_reuse_revokes_the_family(
        self, client, issuer, redis, person, test_db
    ):
        tokens = _signed_in(client, person)
        refresh = {"grant_type": "refresh_token", "client_id": CLI}
        first = client.post(
            "/oauth/token", data={**refresh, "refresh_token": tokens["refresh_token"]}, headers=FORM
        )
        assert first.status_code == 200
        rotated = first.json()["refresh_token"]
        assert rotated != tokens["refresh_token"]
        reuse = client.post(
            "/oauth/token", data={**refresh, "refresh_token": tokens["refresh_token"]}, headers=FORM
        )
        assert reuse.json() == {"error": "invalid_grant"}
        after_reuse = client.post(
            "/oauth/token", data={**refresh, "refresh_token": rotated}, headers=FORM
        )
        assert after_reuse.json() == {"error": "invalid_grant"}

    def test_refresh_for_another_client_is_refused_without_rotating(
        self, client, issuer, redis, person
    ):
        tokens = _signed_in(client, person)
        other = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": "https://other.example/client.json",
                "refresh_token": tokens["refresh_token"],
            },
            headers=FORM,
        )
        assert other.json() == {"error": "invalid_grant"}
        own = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": CLI,
                "refresh_token": tokens["refresh_token"],
            },
            headers=FORM,
        )
        assert own.status_code == 200

    def test_web_refresh_route_refuses_oauth_refresh_tokens(self, client, issuer, redis, person):
        tokens = _signed_in(client, person)
        response = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
        assert response.status_code in (400, 401, 403)


# ---------------------------------------------------------------------------
# Audience, grant binding and revocation


class TestTokenChecks:
    def _grant(self, test_db, user, client_id=CLI) -> OAuthGrant:
        grant = OAuthGrant(
            user_id=user.id,
            client_id=client_id,
            client_name="x",
            scope="full",
            token_epoch=datetime.now(timezone.utc) - timedelta(seconds=5),
        )
        test_db.add(grant)
        test_db.commit()
        return grant

    def _token(self, user, row, **overrides) -> str:
        args = {
            "azp": row.client_id,
            "aud": RHESIS_TOKEN_AUDIENCE,
            "scope": "full",
            "epoch": row.token_epoch,
            "grant": str(row.id),
        }
        args.update(overrides)
        return create_session_token(user, **args)

    def test_a_valid_grant_token_works(self, client, person, test_db):
        grant = self._grant(test_db, person)
        assert _whoami(client, self._token(person, grant)).status_code == 200

    def test_wrong_audience_is_refused(self, client, person, test_db):
        grant = self._grant(test_db, person)
        token = self._token(person, grant, aud="some-other-api")
        assert _whoami(client, token).status_code == 401

    def test_grant_of_another_user_is_refused(self, client, person, test_db):
        _, other, _ = create_test_organization_and_user(
            test_db, f"Other {uuid.uuid4().hex[:6]}", f"o_{uuid.uuid4().hex[:6]}@rhesis-test.com"
        )
        grant = self._grant(test_db, other)
        assert _whoami(client, self._token(person, grant)).status_code == 401

    def test_grant_of_another_client_is_refused(self, client, person, test_db):
        grant = self._grant(test_db, person, client_id="https://a.example/c.json")
        token = self._token(person, grant, azp="https://b.example/c.json")
        assert _whoami(client, token).status_code == 401

    def test_unknown_grant_is_refused(self, client, person, test_db):
        grant = self._grant(test_db, person)
        token = self._token(person, grant, grant=str(uuid.uuid4()))
        assert _whoami(client, token).status_code == 401

    def test_token_older_than_the_grant_epoch_is_refused(self, client, person, test_db):
        grant = self._grant(test_db, person)
        token = self._token(person, grant)
        grant.token_epoch = datetime.now(timezone.utc) + timedelta(seconds=5)
        test_db.commit()
        assert _whoami(client, token).status_code == 401

    def test_grant_claim_needs_azp(self, person):
        with pytest.raises(ValueError):
            create_session_token(person, grant=str(uuid.uuid4()))

    @pytest.mark.parametrize("drop", ["azp", "epoch", "aud"])
    def test_signed_token_missing_a_binding_claim_is_refused(self, client, person, test_db, drop):
        """The fail-open trap: without azp, aud and epoch nothing else gets checked."""
        grant = self._grant(test_db, person)
        claims = _claims(self._token(person, grant))
        claims.pop(drop)
        forged = jwt.encode(claims, get_secret_key(), algorithm=get_jwt_algorithm())
        assert _whoami(client, forged).status_code == 401

    def test_revoking_a_grant_ends_its_tokens_now(self, client, issuer, redis, person, test_db):
        tokens = _signed_in(client, person)
        assert _whoami(client, tokens["access_token"]).status_code == 200
        grants = client.get("/oauth/grants", headers=_session_headers(person)).json()
        assert [g["client_id"] for g in grants] == [CLI]
        deleted = client.delete(
            f"/oauth/grants/{grants[0]['id']}", headers=_session_headers(person)
        )
        assert deleted.status_code == 204
        assert _whoami(client, tokens["access_token"]).status_code == 401
        refreshed = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": CLI,
                "refresh_token": tokens["refresh_token"],
            },
            headers=FORM,
        )
        assert refreshed.json() == {"error": "invalid_grant"}
        assert client.get("/oauth/grants", headers=_session_headers(person)).json() == []

    def test_a_person_cannot_revoke_someone_elses_grant(
        self, client, issuer, redis, person, test_db
    ):
        _, other, _ = create_test_organization_and_user(
            test_db, f"Other {uuid.uuid4().hex[:6]}", f"o_{uuid.uuid4().hex[:6]}@rhesis-test.com"
        )
        test_db.commit()
        tokens = _signed_in(client, person)
        grant_id = _claims(tokens["access_token"])["grant"]
        response = client.delete(f"/oauth/grants/{grant_id}", headers=_session_headers(other))
        assert response.status_code == 404
        grant = test_db.query(OAuthGrant).filter(OAuthGrant.id == grant_id).one()
        assert grant.revoked_at is None

    def test_rfc7009_revoke_with_the_refresh_token(self, client, issuer, redis, person, test_db):
        tokens = _signed_in(client, person)
        response = client.post(
            "/oauth/revoke",
            data={"token": tokens["refresh_token"], "client_id": CLI},
            headers=FORM,
        )
        assert response.status_code == 200
        assert _whoami(client, tokens["access_token"]).status_code == 401
        rows = (
            test_db.query(RefreshToken)
            .filter(RefreshToken.client_id.like("oauth:%"), RefreshToken.user_id == person.id)
            .all()
        )
        assert rows and all(row.revoked_at is not None for row in rows)

    def test_revoke_answers_200_for_anything(self, client, issuer):
        response = client.post("/oauth/revoke", data={"token": "nonsense"}, headers=FORM)
        assert response.status_code == 200


class TestScopes:
    def test_read_scope_narrows_the_principal(self, client, issuer, redis, person):
        code, verifier, params = _approve(client, person, scope="read")
        tokens = _exchange(client, code, verifier, params).json()
        assert tokens["scope"] == "read"
        assert _claims(tokens["access_token"])["scope"] == "read"

    def test_full_and_read_collapse_to_full(self, client, issuer, redis, person):
        code, verifier, params = _approve(client, person, scope="read full")
        assert _exchange(client, code, verifier, params).json()["scope"] == "full"

    @pytest.mark.asyncio
    async def test_read_token_sets_read_only_capabilities(self, person):
        from types import SimpleNamespace

        from fastapi.security import HTTPAuthorizationCredentials

        from rhesis.backend.app.auth.principal import REQUEST_STATE_API_TOKEN_SCOPES
        from rhesis.backend.app.auth.user_utils import get_authenticated_user_with_context

        grant_epoch = datetime.now(timezone.utc) - timedelta(seconds=5)
        token = create_session_token(
            person,
            azp=CLI,
            aud=RHESIS_TOKEN_AUDIENCE,
            scope="read",
            epoch=grant_epoch,
        )
        request = SimpleNamespace(session={}, state=SimpleNamespace())
        await get_authenticated_user_with_context(
            request,
            credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials=token),
            secret_key=get_secret_key(),
        )
        scopes = getattr(request.state, REQUEST_STATE_API_TOKEN_SCOPES)
        assert scopes and all(cap.endswith(":read") for cap in scopes)


# ---------------------------------------------------------------------------
# The local-instance client (cloud side of the cloud link)


class TestLocalInstanceClient:
    REDIRECT = "http://localhost:8080/platform/cloud_link/callback"

    def test_models_consent_returns_a_scoped_platform_key(
        self, client, issuer, redis, person, test_db
    ):
        code, verifier, params = _approve(
            client, person, client_id=LOCAL, redirect_uri=self.REDIRECT
        )
        response = _exchange(client, code, verifier, params)
        body = response.json()
        assert body["access_token"].startswith("rh-")
        assert body["scope"] == "models"
        assert "refresh_token" not in body
        row = test_db.query(Token).filter(Token.user_id == person.id).all()
        key_row = [r for r in row if r.name == "Local Rhesis instance"][0]
        assert key_row.project_id is None
        assert key_row.scopes and "token:create" not in key_row.scopes
        assert test_db.query(OAuthGrant).filter(OAuthGrant.user_id == person.id).count() == 0

    def test_local_instance_client_only_gets_models(self, client, issuer, redis, person):
        params, _ = _authorize_params(client_id=LOCAL, redirect_uri=self.REDIRECT, scope="full")
        response = client.post(
            "/oauth/authorize/preview", json=params, headers=_session_headers(person)
        )
        assert "invalid_scope" in response.json()["redirect_to"]

    def test_local_instance_redirect_must_be_its_callback(self, client, issuer, person):
        params, _ = _authorize_params(client_id=LOCAL, redirect_uri=REDIRECT)
        response = client.post(
            "/oauth/authorize/preview", json=params, headers=_session_headers(person)
        )
        assert response.status_code == 400


# ---------------------------------------------------------------------------
# Third-party clients (Client ID Metadata Documents)


class TestMetadataDocuments:
    CLIENT = "https://agent.example/oauth/client.json"

    @pytest.fixture
    def document(self, monkeypatch):
        from rhesis.backend.app.auth import oauth_clients

        oauth_clients._cache.clear()
        doc = {
            "client_id": self.CLIENT,
            "client_name": "Some Agent",
            "redirect_uris": ["http://localhost/callback", "https://agent.example/cb"],
        }

        async def fetch(client_id):
            assert client_id == self.CLIENT
            return dict(doc)

        monkeypatch.setattr(oauth_clients, "_fetch_document", fetch)
        yield doc
        oauth_clients._cache.clear()

    def _preview(self, client, person, **extra):
        params, _ = _authorize_params(client_id=self.CLIENT, **extra)
        return client.post(
            "/oauth/authorize/preview", json=params, headers=_session_headers(person)
        )

    def test_third_party_client_is_marked(self, client, issuer, person, document):
        response = self._preview(client, person, redirect_uri="http://localhost:4000/callback")
        assert response.json()["client"]["first_party"] is False
        assert response.json()["client"]["name"] == "Some Agent"

    def test_exact_https_redirect(self, client, issuer, person, document):
        assert self._preview(client, person, redirect_uri="https://agent.example/cb").status_code
        bad = self._preview(client, person, redirect_uri="https://agent.example/cb2")
        assert bad.status_code == 400

    @pytest.mark.parametrize(
        "change",
        [
            {"client_id": "https://elsewhere.example/c.json"},
            {"token_endpoint_auth_method": "client_secret_basic"},
            {"redirect_uris": []},
        ],
    )
    def test_bad_documents_are_refused(self, client, issuer, person, document, change):
        document.update(change)
        response = self._preview(client, person, redirect_uri="http://localhost:1/callback")
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_client"

    @pytest.mark.parametrize(
        "client_id",
        [
            "http://agent.example/c.json",
            "https://agent.example/",
            "https://10.0.0.1/c.json",
            "https://user:pw@agent.example/c.json",
            "not a url",
        ],
    )
    def test_bad_client_ids_are_refused_before_any_fetch(
        self, client, issuer, person, monkeypatch, client_id
    ):
        from rhesis.backend.app.auth import oauth_clients

        async def never(_):
            raise AssertionError("fetched")

        monkeypatch.setattr(oauth_clients, "_fetch_document", never)
        params, _ = _authorize_params(client_id=client_id)
        response = client.post(
            "/oauth/authorize/preview", json=params, headers=_session_headers(person)
        )
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_client"
