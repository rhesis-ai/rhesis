"""Tests for SSO router helpers and endpoint logic.

Pure unit tests that mock DB and encryption -- no network or Postgres needed.
"""

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from rhesis.backend.app.config.settings import get_application_settings


@pytest.fixture(autouse=True)
def clear_application_settings_cache():
    get_application_settings.cache_clear()
    yield
    get_application_settings.cache_clear()


# ---------------------------------------------------------------------------
# _validate_return_to
# ---------------------------------------------------------------------------


class TestValidateReturnTo:
    def _validate(self, val):
        from rhesis.backend.ee.sso.router import _validate_return_to

        return _validate_return_to(val)

    def test_none_defaults_to_dashboard(self):
        assert self._validate(None) == "/architect"

    def test_empty_defaults_to_dashboard(self):
        assert self._validate("") == "/architect"

    def test_valid_relative_path(self):
        assert self._validate("/settings") == "/settings"

    def test_valid_nested_path(self):
        assert self._validate("/org/settings/sso") == "/org/settings/sso"

    def test_absolute_http_blocked(self):
        assert self._validate("http://evil.com") == "/architect"

    def test_absolute_https_blocked(self):
        assert self._validate("https://evil.com/foo") == "/architect"

    def test_protocol_relative_blocked(self):
        assert self._validate("//evil.com") == "/architect"

    def test_javascript_scheme_blocked(self):
        assert self._validate("javascript:alert(1)") == "/architect"

    def test_data_scheme_blocked(self):
        assert self._validate("data:text/html,<h1>x</h1>") == "/architect"

    def test_backslash_blocked(self):
        assert self._validate("\\\\evil.com") == "/architect"

    def test_encoded_double_slash_blocked(self):
        assert self._validate("/%2f/evil.com") == "/architect"

    def test_double_encoded_blocked(self):
        assert self._validate("/%252f%252fevil.com") == "/architect"


# ---------------------------------------------------------------------------
# _generate_pkce
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# check_sso_available
# ---------------------------------------------------------------------------


class TestCheckSSOAvailable:
    def test_available_with_encryption_key(self):
        from rhesis.backend.ee.sso.router import check_sso_available

        assert check_sso_available() is True

    @patch(
        "rhesis.backend.ee.sso.encryption.is_sso_encryption_available",
        return_value=False,
    )
    def test_unavailable_without_encryption(self, _mock):
        from rhesis.backend.ee.sso.router import check_sso_available

        assert check_sso_available() is False


# ---------------------------------------------------------------------------
# SSOConfigRequest with slug
# ---------------------------------------------------------------------------


class TestSSOConfigRequestSlug:
    def test_slug_included(self):
        from rhesis.backend.ee.sso.router import SSOConfigRequest

        req = SSOConfigRequest(
            issuer_url="https://idp.example.com",
            client_id="test",
            slug="acme-corp",
        )
        assert req.slug == "acme-corp"

    def test_slug_defaults_to_none(self):
        from rhesis.backend.ee.sso.router import SSOConfigRequest

        req = SSOConfigRequest(
            issuer_url="https://idp.example.com",
            client_id="test",
        )
        assert req.slug is None


# ---------------------------------------------------------------------------
# _get_sso_config - decryption and parsing
# ---------------------------------------------------------------------------


class TestGetSSOConfig:
    def test_no_config_returns_none(self):
        from rhesis.backend.ee.sso.router import _get_sso_config

        org = SimpleNamespace(id=uuid4(), sso_config=None)
        assert _get_sso_config(org) is None

    def test_empty_dict_returns_none(self):
        from rhesis.backend.ee.sso.router import _get_sso_config

        org = SimpleNamespace(id=uuid4(), sso_config={})
        assert _get_sso_config(org) is None

    def test_valid_config_with_encrypted_secret(self):
        from rhesis.backend.ee.sso.encryption import sso_encrypt
        from rhesis.backend.ee.sso.router import _get_sso_config

        encrypted = sso_encrypt("my-secret")
        org = SimpleNamespace(
            id=uuid4(),
            sso_config={
                "enabled": True,
                "provider_type": "oidc",
                "issuer_url": "https://idp.example.com",
                "client_id": "my-client",
                "client_secret": encrypted,
                "scopes": "openid email profile",
                "auto_provision_users": False,
                "allowed_domains": None,
                "allowed_auth_methods": None,
            },
        )
        config = _get_sso_config(org)
        assert config is not None
        assert config.client_id == "my-client"
        assert config.get_secret_value() == "my-secret"

    def test_plaintext_secret_fallback_in_dev(self, monkeypatch):
        from rhesis.backend.ee.sso.router import _get_sso_config

        monkeypatch.setenv("BACKEND_ENV", "development")
        get_application_settings.cache_clear()

        org = SimpleNamespace(
            id=uuid4(),
            sso_config={
                "enabled": True,
                "provider_type": "oidc",
                "issuer_url": "http://localhost:8180/realms/dev",
                "client_id": "dev-client",
                "client_secret": "plain-text-secret",
                "scopes": "openid email profile",
                "auto_provision_users": False,
            },
        )
        config = _get_sso_config(org)
        assert config is not None
        assert config.get_secret_value() == "plain-text-secret"

    def test_corrupt_config_returns_none(self):
        from rhesis.backend.ee.sso.router import _get_sso_config

        org = SimpleNamespace(
            id=uuid4(),
            sso_config={"issuer_url": "not-valid", "client_id": "x"},
        )
        assert _get_sso_config(org) is None


# ---------------------------------------------------------------------------
# sso_callback -- tenant GUC setup
# ---------------------------------------------------------------------------


class TestSSOCallbackTenantContext:
    """The callback must set the RLS GUCs before provisioning a user.

    The route runs on ``get_db_session``, which sets no tenant GUCs (the user's
    identity is unknown until the IdP responds).  Auto-provisioning a new user
    writes RLS-protected tenant tables via the org-membership hook, and those
    policies read ``app.current_organization``.  Without the GUCs, a first-time
    SSO login dies with ``unrecognized configuration parameter
    "app.current_organization"``.  Same contract every other
    ``on_user_org_assigned`` caller follows (``routers/organization.py``,
    ``local_init.py``).
    """

    ORG_SLUG = "example-org"

    @pytest.fixture
    def callback_env(self, monkeypatch):
        """Patch out everything the callback touches, recording call order."""
        from rhesis.backend.app.utils.rate_limit import limiter
        from rhesis.backend.ee.sso import router as sso_router

        # The route is rate limited; the decorator short-circuits on `enabled`
        # so the coroutine can be awaited directly.
        monkeypatch.setattr(limiter, "enabled", False)

        org = SimpleNamespace(id=uuid4())
        user = SimpleNamespace(id=uuid4())
        auth_user = SimpleNamespace(email="new.user@example.com", raw_data={})
        calls = []

        def _record(name, retval=None):
            def _fn(*args, **kwargs):
                calls.append((name, args, kwargs))
                return retval

            return _fn

        async def _authenticate(*args, **kwargs):
            return auth_user

        monkeypatch.setattr(
            sso_router,
            "verify_signed_state",
            lambda _s: {"org_id": self.ORG_SLUG, "nonce": "n", "return_to": "/architect"},
        )
        monkeypatch.setattr(sso_router, "check_sso_available", lambda: True)
        monkeypatch.setattr(sso_router, "_get_org_or_404", lambda _db, _slug: org)
        monkeypatch.setattr(
            sso_router,
            "_get_sso_config",
            lambda _org: SimpleNamespace(enabled=True, role_mapping=None),
        )
        monkeypatch.setattr(
            sso_router,
            "_get_sso_callback_url",
            lambda _request: "https://app.example/api/backend/auth/sso/callback",
        )
        monkeypatch.setattr(
            sso_router,
            "OIDCProvider",
            lambda _cfg: SimpleNamespace(authenticate=_authenticate),
        )

        # raising=False so that removing the call (or its import) surfaces as the
        # assertion below rather than an AttributeError in this fixture.
        monkeypatch.setattr(
            sso_router,
            "set_session_variables",
            _record("set_session_variables"),
            raising=False,
        )
        monkeypatch.setattr(
            sso_router, "find_or_create_sso_user", _record("find_or_create_sso_user", user)
        )
        monkeypatch.setattr(sso_router, "find_sso_user_in_org", lambda *_a: None)
        monkeypatch.setattr(sso_router, "store_claims_snapshot", lambda *_a: None)

        monkeypatch.setattr(sso_router, "audit_log", _record("audit_log"))
        monkeypatch.setattr(sso_router, "record_user_event", _record("record_user_event"))
        monkeypatch.setattr(sso_router, "record_failed_sign_in", _record("record_failed_sign_in"))
        monkeypatch.setattr(
            sso_router, "create_session_token", _record("create_session_token", "sess")
        )
        monkeypatch.setattr(
            sso_router, "create_refresh_token", _record("create_refresh_token", "refresh")
        )

        async def _build_redirect_url(*args, **kwargs):
            calls.append(("build_redirect_url", args, kwargs))
            return "https://app.example/auth/signin?code=abc"

        monkeypatch.setattr(sso_router, "build_redirect_url", _build_redirect_url)

        request = SimpleNamespace(
            session={"sso_code_verifier": "verifier", "sso_org_id": self.ORG_SLUG},
            # What the frontend BFF sends; the callback refuses direct hits.
            headers={"X-Rhesis-Client": "web"},
        )
        db = SimpleNamespace(commit=lambda: calls.append(("commit", (), {})), flush=lambda: None)

        return SimpleNamespace(
            org=org,
            user=user,
            calls=calls,
            request=request,
            db=db,
            names=lambda: [c[0] for c in calls],
        )

    async def _run(self, env):
        from rhesis.backend.ee.sso.router import sso_callback

        return await sso_callback(
            request=env.request, code="authcode", state="signedstate", db=env.db
        )

    @pytest.mark.asyncio
    async def test_guc_set_before_user_provisioning(self, callback_env):
        await self._run(callback_env)

        names = callback_env.names()
        assert "set_session_variables" in names, (
            "callback never set the tenant GUCs; first-time SSO login will fail "
            "with 'unrecognized configuration parameter'"
        )
        assert names.index("set_session_variables") < names.index("find_or_create_sso_user"), (
            "GUCs must be set before provisioning, which writes RLS-protected tables"
        )

    @pytest.mark.asyncio
    async def test_guc_uses_resolved_org_uuid_not_slug(self, callback_env):
        await self._run(callback_env)

        matches = [c for c in callback_env.calls if c[0] == "set_session_variables"]
        assert matches, "callback never set the tenant GUCs"
        _name, args, _kwargs = matches[0]

        assert args[0] is callback_env.db
        # The org UUID, not the slug from the signed state -- RLS compares
        # organization_id against this value.
        assert args[1] == str(callback_env.org.id)
        assert args[1] != self.ORG_SLUG


class TestSSOCallbackHandshake:
    """The callback runs behind the BFF and ends the handshake it started."""

    ORG_SLUG = TestSSOCallbackTenantContext.ORG_SLUG
    callback_env = TestSSOCallbackTenantContext.callback_env
    _run = TestSSOCallbackTenantContext._run

    @pytest.mark.asyncio
    async def test_session_is_emptied_after_a_sign_in(self, callback_env):
        # An empty session makes SessionMiddleware expire the rhesis-oauth cookie,
        # so no backend login is left behind in the browser.
        await self._run(callback_env)

        assert callback_env.request.session == {}

    @pytest.mark.asyncio
    async def test_the_browser_remembers_the_organization(self, callback_env):
        resp = await self._run(callback_env)

        cookie = resp.headers["set-cookie"]
        assert cookie.startswith(f"rhesis-sso-org={callback_env.org.id};")
        assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()

    @pytest.mark.asyncio
    async def test_session_is_emptied_after_a_rejected_sign_in(self, callback_env, monkeypatch):
        from rhesis.backend.ee.sso import router as sso_router
        from rhesis.backend.ee.sso.user_utils import SSOLoginError

        def _reject(*args, **kwargs):
            raise SSOLoginError("domain_not_allowed")

        monkeypatch.setattr(sso_router, "find_or_create_sso_user", _reject)

        resp = await self._run(callback_env)

        assert callback_env.request.session == {}
        assert "set-cookie" not in resp.headers

    @pytest.mark.asyncio
    async def test_direct_hit_on_the_api_host_is_refused(self, callback_env):
        callback_env.request.headers = {}
        callback_env.request.url = SimpleNamespace(path="/auth/sso/callback")

        with pytest.raises(HTTPException) as exc:
            await self._run(callback_env)

        assert exc.value.status_code == 400
        assert "/api/backend/auth/sso/callback" in exc.value.detail
        # Refused before touching the handshake: nothing was consumed.
        assert callback_env.request.session["sso_code_verifier"] == "verifier"


class TestSSOCallbackAudit:
    """The callback's audit log entries, on top of the harness above."""

    ORG_SLUG = TestSSOCallbackTenantContext.ORG_SLUG
    callback_env = TestSSOCallbackTenantContext.callback_env
    _run = TestSSOCallbackTenantContext._run

    @pytest.mark.asyncio
    async def test_sign_in_is_recorded_on_its_own_session(self, callback_env):
        # Not in the login transaction, so a failed audit write cannot block the sign-in.
        await self._run(callback_env)

        (_name, args, kwargs) = next(c for c in callback_env.calls if c[0] == "record_user_event")
        assert args == ("session.signed_in", callback_env.user)
        assert "db" not in kwargs

    @pytest.mark.asyncio
    async def test_rejected_sign_in_is_recorded_against_the_resolved_org(
        self, callback_env, monkeypatch
    ):
        from rhesis.backend.ee.sso import router as sso_router
        from rhesis.backend.ee.sso.user_utils import SSOLoginError

        def _reject(*args, **kwargs):
            raise SSOLoginError("domain_not_allowed")

        monkeypatch.setattr(sso_router, "find_or_create_sso_user", _reject)

        await self._run(callback_env)

        (_name, args, kwargs) = next(
            c for c in callback_env.calls if c[0] == "record_failed_sign_in"
        )
        assert args == (callback_env.db, "new.user@example.com")
        # The org's id, not the slug the signed state carried.
        assert kwargs == {"organization_id": callback_env.org.id}
        assert "record_user_event" not in callback_env.names()


class TestSSOCallbackErrorPage:
    """Every failed sign-in lands on the friendly error page with a public code and a
    reference, while the real reason goes to the log."""

    ORG_SLUG = TestSSOCallbackTenantContext.ORG_SLUG
    callback_env = TestSSOCallbackTenantContext.callback_env
    _run = TestSSOCallbackTenantContext._run

    @staticmethod
    def _query(resp):
        from urllib.parse import parse_qs, urlparse

        url = urlparse(resp.headers["location"])
        assert url.path == "/auth/sso-error"
        return {k: v[0] for k, v in parse_qs(url.query).items()}

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "reason, code",
        [
            ("domain_not_allowed", "domain_not_allowed"),
            ("auto_provision_disabled", "not_invited"),
            ("seat_limit_reached", "no_seats"),
            ("cross_org_collision", "account_elsewhere"),
            ("no_matching_group", "no_access"),
            ("groups_unavailable", "groups_unavailable"),
            ("something_new", "login_failed"),
        ],
    )
    async def test_refusal_reason_becomes_public_code(
        self, callback_env, monkeypatch, caplog, reason, code
    ):
        from rhesis.backend.app.utils.request_context import reset_request_id, set_request_id
        from rhesis.backend.ee.sso import router as sso_router
        from rhesis.backend.ee.sso.user_utils import SSOLoginError

        def _reject(*args, **kwargs):
            raise SSOLoginError(reason)

        monkeypatch.setattr(sso_router, "find_or_create_sso_user", _reject)
        callback_env.request.session["return_to"] = "/tests?q=a%2Bb"
        token = set_request_id("req123")
        try:
            with caplog.at_level("WARNING"):
                resp = await self._run(callback_env)
        finally:
            reset_request_id(token)

        assert self._query(resp) == {
            "error": code,
            "ref": "req123",
            "org": self.ORG_SLUG,
            "return_to": "/tests?q=a%2Bb",
        }
        assert f"reason={reason}" in caplog.text

    @pytest.mark.asyncio
    async def test_idp_error_is_logged_and_shown(self, callback_env, caplog):
        from rhesis.backend.ee.sso.router import sso_callback

        with caplog.at_level("WARNING"):
            resp = await sso_callback(
                request=callback_env.request,
                code="",
                state="",
                error="access_denied",
                db=callback_env.db,
            )
        assert self._query(resp)["error"] == "idp_denied"
        assert "access_denied" in caplog.text

    @pytest.mark.asyncio
    async def test_unverified_email_has_its_own_code(self, callback_env, monkeypatch):
        from rhesis.backend.ee.sso import router as sso_router
        from rhesis.backend.ee.sso.oidc import SSOAuthError

        async def _authenticate(*args, **kwargs):
            raise SSOAuthError("email_unverified", "unverified")

        monkeypatch.setattr(
            sso_router, "OIDCProvider", lambda _cfg: SimpleNamespace(authenticate=_authenticate)
        )
        resp = await self._run(callback_env)
        assert self._query(resp)["error"] == "email_unverified"

    @pytest.mark.asyncio
    async def test_unexpected_error_is_generic(self, callback_env, monkeypatch, caplog):
        from rhesis.backend.ee.sso import router as sso_router

        def _boom(*args, **kwargs):
            raise RuntimeError("db exploded")

        monkeypatch.setattr(sso_router, "find_or_create_sso_user", _boom)
        with caplog.at_level("WARNING"):
            resp = await self._run(callback_env)
        assert self._query(resp)["error"] == "login_failed"
        assert "db exploded" in caplog.text
