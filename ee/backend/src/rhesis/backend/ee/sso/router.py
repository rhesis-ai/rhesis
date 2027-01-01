"""SSO authentication and admin endpoints.

Contains:
- GET /auth/sso/{org_id} -- Initiates SSO login
- GET /auth/sso/callback -- Handles OIDC callback
- GET /organizations/{id}/sso -- Get SSO config (masked)
- PUT /organizations/{id}/sso -- Set/update SSO config
- DELETE /organizations/{id}/sso -- Remove SSO config
- POST /organizations/{id}/sso/test -- Test OIDC discovery
"""

import logging
import secrets
from functools import partial
from typing import List, Optional

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.pkce import generate_pkce
from rhesis.backend.app.auth.refresh_token_utils import create_refresh_token
from rhesis.backend.app.auth.token_utils import create_session_token
from rhesis.backend.app.auth.url_utils import (
    DEFAULT_RETURN_TO,
    SSO_ORG_COOKIE_MAX_AGE_SECONDS,
    SSO_ORG_COOKIE_NAME,
    build_redirect_url,
    oauth_callback_base,
    require_bff,
    safe_return_path,
)
from rhesis.backend.app.config.settings import (
    get_application_settings,
    get_frontend_settings,
)
from rhesis.backend.app.database import set_session_variables
from rhesis.backend.app.dependencies import OffLoopSession, get_off_loop_db_session
from rhesis.backend.app.features import FeatureName, FeatureRegistry
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.schemas.organization import SLUG_RE as _SLUG_RE
from rhesis.backend.app.services.audit_events import (
    SIGNED_IN,
    record_failed_sign_in,
    record_user_event,
)
from rhesis.backend.app.utils.rate_limit import limiter
from rhesis.backend.app.utils.ssrf_http_client import SafeHttpClient, SSRFError
from rhesis.backend.ee.sso.audit import SSOAuditEvent, audit_log
from rhesis.backend.ee.sso.encryption import sso_decrypt, sso_encrypt
from rhesis.backend.ee.sso.login_errors import login_error_redirect
from rhesis.backend.ee.sso.oidc import (
    OIDCProvider,
    verify_signed_state,
)
from rhesis.backend.ee.sso.providers import catalog as provider_catalog
from rhesis.backend.ee.sso.providers import detect_provider
from rhesis.backend.ee.sso.rate_limits import (
    SSO_ADMIN_RATE_LIMIT,
    SSO_ADMIN_READ_RATE_LIMIT,
    SSO_CALLBACK_RATE_LIMIT,
    SSO_LOGIN_RATE_LIMIT,
    SSO_TEST_CONNECTION_RATE_LIMIT,
)
from rhesis.backend.ee.sso.role_mapping import (
    RoleMappingInvalid,
    apply_decision,
    decide_for_claims,
    first_sso_sign_in,
    groups_unknown,
    is_owner,
    preview_mapping,
    seen_claims,
    store_claims_snapshot,
    validate_mapping_refs,
)
from rhesis.backend.ee.sso.runtime_check import sso_runtime_check
from rhesis.backend.ee.sso.schemas import ClaimPath, RoleMapping, SSOConfig
from rhesis.backend.ee.sso.user_utils import (
    SSOLoginError,
    find_or_create_sso_user,
    find_sso_user_in_org,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["SSO"])


# =============================================================================
# Helpers
# =============================================================================


def check_sso_available(organization: Optional[Organization] = None) -> bool:
    """Return ``True`` iff SSO can be served at all.

    With ``organization`` set, this is the full per-tenant check
    (registered + licensed + runtime ready). Without it, this checks
    registration plus the runtime precondition directly — which is what
    the OIDC callback needs as an early bailout *before* the signed state
    has been validated and the org resolved. ``is_registered`` alone does
    not run the runtime check (it is the cheapest, license/runtime-agnostic
    tier), so it is paired with an explicit ``sso_runtime_check()`` call
    here. The license decision is made downstream once the org is in hand
    (typically by reading the SSO config from the DB; full per-tenant
    gating arrives with the JWT license provider).
    """
    if organization is None:
        if not FeatureRegistry.is_registered(FeatureName.SSO):
            return False
        return sso_runtime_check()
    return FeatureRegistry.is_available(FeatureName.SSO, organization)


def _get_sso_config(organization: Organization) -> Optional[SSOConfig]:
    """Load and validate SSO config from an organization's JSON column."""
    if not organization.sso_config:
        return None
    try:
        config_data = dict(organization.sso_config)
        if "client_secret" in config_data and isinstance(config_data["client_secret"], str):
            try:
                config_data["client_secret"] = sso_decrypt(config_data["client_secret"])
            except Exception:
                if get_application_settings().is_local_development:
                    logger.warning(
                        "SSO client_secret decryption failed for org %s; "
                        "allowing plaintext fallback in local development",
                        organization.id,
                    )
                else:
                    logger.error(
                        "SSO client_secret decryption failed for org %s; "
                        "config unusable (key rotation or corruption?)",
                        organization.id,
                    )
                    return None
        return SSOConfig(**config_data)
    except Exception as e:
        logger.error("Invalid SSO config for org %s: %s", organization.id, e)
        return None


def _get_org_or_404(db: Session, org_identifier: str) -> Organization:
    """Look up org by UUID or slug, raise uniform 404.

    Tries UUID first; if the identifier is not a valid UUID, falls back to
    slug lookup.  Returns the same generic 404 in all failure cases to
    prevent organization enumeration.
    """
    from uuid import UUID as _UUID

    org = None
    try:
        _UUID(org_identifier)
        org = db.query(Organization).filter(Organization.id == org_identifier).first()
    except ValueError:
        org = db.query(Organization).filter(Organization.slug == org_identifier.lower()).first()

    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="SSO is not available",
        )
    return org


def _validate_return_to(return_to: Optional[str]) -> str:
    """``return_to`` unchanged when it is a same-origin path, else the default.

    The path is also checked decoded, so %2F%2F, %5C or %09 can't slip past. The query
    stays encoded: an app's sign-in request carries a ``+`` or an encoded ``&`` in it.
    """
    from urllib.parse import unquote

    target = safe_return_path(return_to)
    path = target.partition("?")[0].partition("#")[0]
    return target if safe_return_path(unquote(unquote(path)), default="") else DEFAULT_RETURN_TO


def _get_sso_callback_url(request: Request) -> str:
    """The IdP redirect URI, on the frontend origin where the handshake cookie is."""
    return f"{oauth_callback_base(request)}/auth/sso/callback"


# --- Off-loop database work (see dependencies.get_off_loop_tenant_session) ---
# These run in a worker thread and return plain values, so nothing after the
# call can lazy-load back on the loop.


def _resolve_org_and_config(db: Session, org_identifier: str):
    """Look up the org (404 if absent) and decrypt its SSO config."""
    org = _get_org_or_404(db, org_identifier)
    return org, _get_sso_config(org)


def active_role_mapping(org: Organization, sso_config: SSOConfig) -> Optional[RoleMapping]:
    """The org's role mapping when it is on and RBAC is available, else None."""
    mapping = sso_config.role_mapping
    if mapping is None or not mapping.enabled:
        return None
    if not FeatureRegistry.is_available(FeatureName.RBAC, org):
        logger.warning("SSO role mapping is on for org %s but RBAC is not available", org.id)
        return None
    return mapping


def resolve_sso_user(db: Session, auth_user, org: Organization, sso_config: SSOConfig):
    """Find or provision the user, then apply the org's role mapping. Never commits.

    A mapping that blocks people in no mapped group rejects them before an account is
    created; an existing Owner is never blocked.
    """
    mapping = active_role_mapping(org, sso_config)
    existing = find_sso_user_in_org(db, auth_user.email, org)
    decision = decide_for_claims(db, org.id, mapping, auth_user.raw_data) if mapping else None
    unknown = mapping is not None and groups_unknown(auth_user.raw_data, mapping.claim)
    owner = existing is not None and is_owner(db, org.id, existing.id)
    # With "block", groups that can't be read refuse sign-in rather than let anyone in.
    reason = None
    if decision and decision.blocked:
        reason = "no_matching_group"
    elif unknown and mapping.everyone_else == "block":
        reason = "groups_unavailable"
    if reason and not owner:
        audit_log(
            SSOAuditEvent.USER_REJECTED, str(org.id), email=auth_user.email, reason_code=reason
        )
        raise SSOLoginError(reason)

    user = find_or_create_sso_user(db, auth_user, org, sso_config)
    db.flush()
    # "On create" means the first SSO sign-in, so invited people get their roles too.
    if decision and (mapping.apply == "every_sign_in" or first_sso_sign_in(db, org.id, user.id)):
        apply_decision(db, org.id, user.id, decision)
    if not unknown:  # Keep the last known groups for the editor and preview.
        store_claims_snapshot(db, org.id, user.id, auth_user.raw_data)
    return user


def _complete_sso_login(db: Session, auth_user, org, sso_config):
    """Resolve the user and mint the tokens; returns (user_id, session, refresh).

    This route runs on ``get_db_session``, which sets no tenant GUCs: the user's
    identity is unknown until the IdP responds, so ``get_tenant_db_session``
    cannot be used. Auto-provisioning below writes RLS-protected tenant tables
    (organization_member, project_membership) via the org-membership hook, and
    those policies read ``app.current_organization``. Set the GUCs now that org
    is resolved -- same contract the other hook callers follow
    (routers/organization.py, local_init.py). Without this, provisioning a new
    user fails with 'unrecognized configuration parameter
    "app.current_organization"'.

    The user id is stringified here because ``db.commit()`` expires the ORM
    object; reading ``user.id`` after the helper returns would re-SELECT on the
    event loop.
    """
    set_session_variables(db, str(org.id), "")

    user = resolve_sso_user(db, auth_user, org, sso_config)

    session_token = create_session_token(user)
    refresh_tok = create_refresh_token(db, str(user.id))
    db.commit()
    # After the commit, so a sign-in that failed to commit leaves no row.
    record_user_event(SIGNED_IN, user)

    return str(user.id), session_token, refresh_tok


# =============================================================================
# SSO Auth Endpoints
# =============================================================================


@router.get("/auth/sso/callback")
@limiter.limit(SSO_CALLBACK_RATE_LIMIT)
async def sso_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: Optional[str] = None,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Handle OIDC callback after IdP authentication."""
    require_bff(request)
    try:
        return await _finish_sso_login(request, code, state, error, db)
    finally:
        # The handshake is over either way; the login lives in the auth code.
        # Emptying the session makes SessionMiddleware expire the cookie.
        request.session.clear()


async def _finish_sso_login(
    request: Request, code: str, state: str, error: Optional[str], db: Session
) -> RedirectResponse:
    frontend = get_frontend_settings().url

    def fail(reason: str, **kw) -> RedirectResponse:
        started = request.session
        kw.setdefault("org_id", started.get("sso_org_id", ""))
        return login_error_redirect(frontend, reason, return_to=started.get("return_to", ""), **kw)

    if error:
        return fail("idp_error", detail=error)

    if not code or not state:
        return fail("invalid_callback", detail="missing code or state")

    # Validate signed state
    try:
        state_payload = verify_signed_state(state)
    except ValueError as e:
        return fail("invalid_state", detail=e)

    org_id = state_payload.get("org_id", "")
    state_nonce = state_payload.get("nonce", "")
    state_return_to = state_payload.get("return_to", "/architect")

    # Cross-check org_id from state against session (defense in depth)
    session_org_id = request.session.get("sso_org_id", "")
    if session_org_id and session_org_id != org_id:
        return fail("org_mismatch", org_id=org_id, detail=f"session org {session_org_id}")

    if not check_sso_available():
        return fail("sso_unavailable", org_id=org_id, detail="SSO not licensed")

    try:
        org, sso_config = await anyio.to_thread.run_sync(_resolve_org_and_config, db, org_id)
    except HTTPException:
        return fail("org_not_found", org_id=org_id)

    if not sso_config or not sso_config.enabled:
        return fail("sso_disabled", org_id=org_id)

    # Retrieve PKCE verifier and nonce from session
    code_verifier = request.session.get("sso_code_verifier", "")
    session_nonce = request.session.get("sso_nonce", "")

    if not code_verifier:
        return fail("missing_verifier", org_id=org_id, detail="no PKCE verifier in session")

    redirect_uri = _get_sso_callback_url(request)

    # Authenticate with OIDC provider
    provider = OIDCProvider(sso_config)
    mapping = active_role_mapping(org, sso_config)
    try:
        auth_user = await provider.authenticate(
            request,
            code=code,
            code_verifier=code_verifier,
            nonce=session_nonce or state_nonce,
            redirect_uri=redirect_uri,
            claim_path=mapping.claim if mapping else None,
        )
    except (ValueError, SSRFError) as e:
        reason = getattr(e, "reason_code", "authentication_failed")
        audit_log(SSOAuditEvent.LOGIN_FAILED, org_id, reason_code=reason)
        return fail(reason, org_id=org_id, detail=e)

    # Org-scoped user resolution, token creation, and redirect.
    # Wrapped in a catch-all so unhandled exceptions (DB constraint
    # violations, missing migrations, etc.) surface as a redirect to
    # the SSO error page with a logged traceback, not a raw 500.
    try:
        try:
            _user_id, session_token, refresh_tok = await anyio.to_thread.run_sync(
                _complete_sso_login, db, auth_user, org, sso_config
            )
        except SSOLoginError as e:
            audit_log(
                SSOAuditEvent.LOGIN_FAILED,
                org_id,
                email=auth_user.email,
                reason_code=e.reason_code,
            )
            await anyio.to_thread.run_sync(
                partial(record_failed_sign_in, db, auth_user.email, organization_id=org.id)
            )
            return fail(e.reason_code, org_id=org_id, email=auth_user.email)

        # The signed state carries the validated return_to for build_redirect_url.
        request.session["return_to"] = state_return_to

        audit_log(
            SSOAuditEvent.LOGIN_SUCCESS,
            org_id,
            email=auth_user.email,
        )

        redirect_url = await build_redirect_url(request, session_token, refresh_tok)
        response = RedirectResponse(url=redirect_url, status_code=302)
        # httpOnly, so that signing out, which clears what scripts can reach, keeps it.
        response.set_cookie(
            SSO_ORG_COOKIE_NAME,
            str(org.id),  # not the slug, which can change hands
            max_age=SSO_ORG_COOKIE_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=get_frontend_settings().secure_cookies,
        )
        return response

    except Exception:
        logger.exception(
            "SSO callback failed for org %s, email %s",
            org_id,
            auth_user.email,
        )
        audit_log(
            SSOAuditEvent.LOGIN_FAILED,
            org_id,
            email=auth_user.email,
            reason_code="internal_error",
        )
        return fail("internal_error", org_id=org_id, email=auth_user.email)


@router.get("/auth/sso/{org_id}")
@limiter.limit(SSO_LOGIN_RATE_LIMIT)
async def sso_login(
    request: Request,
    org_id: str,
    return_to: Optional[str] = None,
    switch_account: bool = False,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Initiate SSO login for an organization."""
    require_bff(request)
    # The browser navigates here, so failures go to the error page, not a JSON body.
    return_to = _validate_return_to(return_to)
    fail = partial(
        login_error_redirect, get_frontend_settings().url, org_id=org_id, return_to=return_to
    )
    if not check_sso_available():
        return fail("sso_unavailable")

    try:
        _org, sso_config = await anyio.to_thread.run_sync(_resolve_org_and_config, db, org_id)
    except HTTPException:
        return fail("org_not_found")

    if not sso_config or not sso_config.enabled:
        return fail("sso_disabled")

    audit_log(SSOAuditEvent.LOGIN_INITIATED, org_id)

    # Generate PKCE pair
    code_verifier, code_challenge = generate_pkce()

    # Generate nonce
    nonce = secrets.token_urlsafe(32)

    # Store in session for callback verification
    request.session["sso_code_verifier"] = code_verifier
    request.session["sso_org_id"] = org_id
    request.session["sso_nonce"] = nonce
    # Preserve original frontend and return_to for build_redirect_url
    original_frontend = request.headers.get("referer", "")
    if original_frontend:
        request.session["original_frontend"] = original_frontend
    request.session["return_to"] = return_to

    redirect_uri = _get_sso_callback_url(request)

    provider = OIDCProvider(sso_config)
    try:
        auth_url = await provider.get_authorization_url(
            request,
            redirect_uri=redirect_uri,
            org_id=org_id,
            code_verifier=code_verifier,
            code_challenge=code_challenge,
            nonce=nonce,
            return_to=return_to,
            switch_account=switch_account,
        )
    except (ValueError, SSRFError) as e:
        return fail("idp_unreachable", detail=e)

    return RedirectResponse(url=auth_url, status_code=302)


# =============================================================================
# SSO Admin API
# =============================================================================


class SSOConfigRequest(BaseModel):
    enabled: bool = False
    provider_type: str = "oidc"
    issuer_url: str
    client_id: str
    client_secret: Optional[str] = None
    scopes: str = "openid email profile"
    auto_provision_users: bool = False
    allowed_domains: Optional[List[str]] = None
    allowed_auth_methods: Optional[List[str]] = None
    allow_insecure_tls: bool = False
    slug: Optional[str] = None
    # Left out of the body: the stored value is kept, so older clients can't wipe it.
    provider: Optional[str] = None
    role_mapping: Optional[RoleMapping] = None


class SSOTestResponse(BaseModel):
    success: bool
    message: str
    #: Provider guessed from the discovery document, when it succeeded.
    provider: Optional[str] = None


class SeenGroupsRequest(BaseModel):
    claim: ClaimPath = "groups"

    @field_validator("claim")
    @classmethod
    def valid_claim(cls, v: ClaimPath) -> ClaimPath:
        return RoleMapping.valid_claim(v)


class DetectProviderRequest(BaseModel):
    issuer_url: str = Field(max_length=2048)


def _check_org_admin(user, request: Request, org_id: str, db: Session) -> None:
    """The two authorization checks, in order. Runs in a worker thread.

    Split out of :func:`_require_org_admin` because ``authorize`` hits the
    database and Redis; on the event loop that would block every other request
    in the worker process.
    """
    from rhesis.backend.app.auth.principal import resolve_principal_from_request
    from rhesis.backend.app.auth.rbac import authorize, denial

    # A request for another org's SSO is recorded in the caller's own org.
    if str(user.organization_id) != org_id or not authorize(
        resolve_principal_from_request(user, request), Permission.SSO.MANAGE, project_id=None, db=db
    ):
        raise denial(
            Permission.SSO.MANAGE, request, user, "Not authorized to manage this organization's SSO"
        )


async def _require_org_admin(request: Request, org_id: str, db: Session):
    """Verify the current user may manage SSO for the specified org.

    Supports both session cookies and Bearer token authentication to work with
    the frontend API client. Two distinct checks, both required:

    1. **Same-org guard**: the caller's own ``organization_id`` must match the
       ``org_id`` path parameter. The org-scoped ``sso:manage`` capability
       (below) is evaluated against the caller's *own* org context — it says
       nothing about the arbitrary ``org_id`` in this URL — so without this
       guard an owner of org A could read/overwrite org B's SSO config
       (including its ``client_secret``) simply by changing the path.
    2. **Role check** via the RBAC PDP (``Permission.SSO.MANAGE``, owner-only
       even in EE): defense-in-depth alongside the ``@capability(...)``-driven
       authz backstop (``apply_authz_backstop`` in ``main.py``) already wired
       on these routes, kept here so this function is correct standalone.

    Authentication is genuinely async (it awaits the bearer scheme and the
    session/token resolver, both of which keep their own database work in a
    worker thread). Both checks above are synchronous database work, so they
    run in :func:`_check_org_admin` off the loop.
    """
    from rhesis.backend.app.auth.user_utils import (
        bearer_scheme,
        get_authenticated_user_with_context,
        get_secret_key,
    )

    credentials = await bearer_scheme(request)
    secret_key = get_secret_key()
    user = await get_authenticated_user_with_context(request, credentials, secret_key)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )

    await anyio.to_thread.run_sync(_check_org_admin, user, request, org_id, db)

    return user


def _read_sso_config(db: Session, org_id: str) -> Optional[dict]:
    """Masked SSO config for the admin UI, or None when the org has none."""
    org = _get_org_or_404(db, org_id)
    sso_config = _get_sso_config(org)

    if not sso_config:
        return None

    result = sso_config.masked_dict()
    result["slug"] = org.slug or ""
    if org.slug:
        result["login_url"] = f"/auth/sso/{org.slug}"
    else:
        result["login_url"] = f"/auth/sso/{org.id}"
    return result


def _resolve_plaintext_secret(org: Organization, body: SSOConfigRequest) -> str:
    """The client_secret to validate and store.

    If the caller omitted or sent an empty client_secret, preserve the
    existing encrypted secret from the database.
    """
    if body.client_secret:
        return body.client_secret

    if org.sso_config and org.sso_config.get("client_secret"):
        existing_config = _get_sso_config(org)
        if not existing_config:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Existing SSO config is corrupted; please provide client_secret again",
            )
        return existing_config.get_secret_value()

    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail="client_secret is required for initial SSO configuration",
    )


def _validate_sso_config(
    body: SSOConfigRequest, plaintext_secret: str, existing: Optional[dict] = None
) -> SSOConfig:
    """Run every SSOConfig field validator over the submitted values."""
    existing = existing or {}
    sent = body.model_fields_set
    try:
        return SSOConfig(
            provider=body.provider if "provider" in sent else existing.get("provider", "oidc"),
            role_mapping=(
                body.role_mapping if "role_mapping" in sent else existing.get("role_mapping")
            ),
            enabled=body.enabled,
            provider_type=body.provider_type,
            issuer_url=body.issuer_url,
            client_id=body.client_id,
            client_secret=SecretStr(plaintext_secret),
            scopes=body.scopes,
            auto_provision_users=body.auto_provision_users,
            allowed_domains=body.allowed_domains,
            allowed_auth_methods=body.allowed_auth_methods,
            allow_insecure_tls=body.allow_insecure_tls,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )


def _resolve_slug_update(db: Session, org: Organization, raw_slug: str) -> Optional[str]:
    """Normalise a requested slug and check it is free. None clears the slug."""
    slug_val = raw_slug.strip().lower() if raw_slug else None
    if slug_val == "":
        slug_val = None
    if slug_val:
        if not _SLUG_RE.match(slug_val) or "--" in slug_val:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Slug must be 3-50 characters, lowercase "
                "alphanumeric and hyphens, no consecutive hyphens",
            )
        existing = (
            db.query(Organization)
            .filter(Organization.slug == slug_val, Organization.id != org.id)
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This slug is already taken",
            )
    return slug_val


def _stored_mapping(stored: dict) -> Optional[RoleMapping]:
    try:
        return RoleMapping.model_validate(stored)
    except ValueError:
        return None


def _check_role_mapping(
    db: Session,
    org: Organization,
    mapping: Optional[RoleMapping],
    stored: Optional[dict] = None,
) -> None:
    """Check a mapping that is on and changed. An unchanged or switched-off mapping never
    blocks saving other SSO settings, even after a role it names was deleted."""
    if mapping is None or not mapping.enabled:
        return
    if stored is not None and mapping == _stored_mapping(stored):
        return
    if not FeatureRegistry.is_available(FeatureName.RBAC, org):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Role mapping needs roles and permissions, which this plan doesn't include",
        )
    try:
        validate_mapping_refs(db, org.id, mapping)
    except RoleMappingInvalid as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))


def _write_sso_config(db: Session, org_id: str, body: SSOConfigRequest, actor_id: str) -> dict:
    """The whole locked read-modify-write, in one transaction and one thread."""
    # SELECT FOR UPDATE to prevent concurrent writes
    org = db.query(Organization).filter(Organization.id == org_id).with_for_update().first()
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="SSO is not available",
        )

    plaintext_secret = _resolve_plaintext_secret(org, body)
    validated = _validate_sso_config(body, plaintext_secret, org.sso_config)
    _check_role_mapping(db, org, validated.role_mapping, (org.sso_config or {}).get("role_mapping"))

    # Encrypt client_secret before storage
    encrypted_secret = sso_encrypt(plaintext_secret)

    # JSON mode: the column is JSON and role mapping rules carry UUIDs.
    config_dict = validated.model_dump(mode="json")
    config_dict["client_secret"] = encrypted_secret

    # Handle slug update
    slug_val = _resolve_slug_update(db, org, body.slug) if body.slug is not None else None

    is_new = org.sso_config is None
    org.sso_config = config_dict
    if body.slug is not None:
        org.slug = slug_val
    db.commit()
    db.refresh(org)

    event = SSOAuditEvent.CONFIG_CREATED if is_new else SSOAuditEvent.CONFIG_UPDATED
    audit_log(
        event,
        org_id,
        actor_id=actor_id,
        details={"fields_changed": [k for k in config_dict if k != "client_secret"]},
    )

    result = validated.masked_dict()
    result["slug"] = org.slug or ""
    if org.slug:
        result["login_url"] = f"/auth/sso/{org.slug}"
    else:
        result["login_url"] = f"/auth/sso/{org.id}"
    return result


def _delete_sso_config(db: Session, org_id: str, actor_id: str) -> None:
    org = _get_org_or_404(db, org_id)
    org.sso_config = None
    org.slug = None
    db.commit()

    audit_log(
        SSOAuditEvent.CONFIG_DELETED,
        org_id,
        actor_id=actor_id,
    )


@router.get("/organizations/{org_id}/sso", **capability(Permission.SSO.MANAGE))
@limiter.limit(SSO_ADMIN_RATE_LIMIT)
async def get_sso_config(
    request: Request,
    org_id: str,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Get SSO configuration for an organization (client_secret masked)."""
    # Authorization side-effect; the returned user isn't used in the response body.
    await _require_org_admin(request, org_id, db)

    if not check_sso_available():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="SSO is not available",
        )

    return await anyio.to_thread.run_sync(_read_sso_config, db, org_id)


@router.put("/organizations/{org_id}/sso", **capability(Permission.SSO.MANAGE))
@limiter.limit(SSO_ADMIN_RATE_LIMIT)
async def update_sso_config(
    request: Request,
    org_id: str,
    body: SSOConfigRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Set or update SSO configuration for an organization."""
    user = await _require_org_admin(request, org_id, db)

    if not check_sso_available():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="SSO is not available",
        )

    return await anyio.to_thread.run_sync(_write_sso_config, db, org_id, body, str(user.id))


@router.delete("/organizations/{org_id}/sso", **capability(Permission.SSO.MANAGE))
@limiter.limit(SSO_ADMIN_RATE_LIMIT)
async def delete_sso_config(
    request: Request,
    org_id: str,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Remove SSO configuration for an organization.

    Unlike get/update, delete intentionally works even when SSO encryption
    is unavailable so that admins can always clean up broken configurations.
    """
    user = await _require_org_admin(request, org_id, db)

    await anyio.to_thread.run_sync(_delete_sso_config, db, org_id, str(user.id))

    return {"status": "deleted"}


@router.post("/organizations/{org_id}/sso/test", **capability(Permission.SSO.MANAGE))
@limiter.limit(SSO_TEST_CONNECTION_RATE_LIMIT)
async def test_sso_connection(
    request: Request,
    org_id: str,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Test OIDC discovery for an org's SSO configuration."""
    # Authorization side-effect; the returned user isn't used in the response body.
    await _require_org_admin(request, org_id, db)

    if not check_sso_available():
        return SSOTestResponse(success=False, message="SSO is not available")

    _org, sso_config = await anyio.to_thread.run_sync(_resolve_org_and_config, db, org_id)

    if not sso_config:
        return SSOTestResponse(success=False, message="SSO is not configured")

    http_client = SafeHttpClient(verify_ssl=not sso_config.allow_insecure_tls)
    discovery_url = f"{sso_config.issuer_url}/.well-known/openid-configuration"

    try:
        resp = await http_client.get(discovery_url)
        resp.raise_for_status()
        metadata = resp.json()

        required_keys = [
            "authorization_endpoint",
            "token_endpoint",
            "jwks_uri",
        ]
        missing = [k for k in required_keys if k not in metadata]
        if missing:
            logger.warning(
                "SSO test for org %s: missing metadata keys: %s",
                org_id,
                missing,
            )
            return SSOTestResponse(
                success=False,
                message="OIDC discovery incomplete",
            )

        return SSOTestResponse(
            success=True,
            message="OIDC discovery successful",
            provider=detect_provider(sso_config.issuer_url, metadata),
        )

    except SSRFError:
        logger.warning("SSO test blocked for org %s: SSRF protection", org_id)
        return SSOTestResponse(
            success=False,
            message="Connection blocked by security policy",
        )
    except Exception as e:
        logger.error("SSO test failed for org %s: %s", org_id, type(e).__name__)
        return SSOTestResponse(
            success=False,
            message="Connection failed",
        )


# =============================================================================
# Role mapping helpers for the admin UI
# =============================================================================


def _seen_groups(db: Session, org_id: str, claim: ClaimPath) -> dict:
    org = _get_org_or_404(db, org_id)
    return seen_claims(db, org.id, claim)


def _preview(db: Session, org_id: str, mapping: RoleMapping) -> dict:
    org = _get_org_or_404(db, org_id)
    _check_role_mapping(db, org, mapping)
    return preview_mapping(db, org.id, mapping)


@router.post("/organizations/{org_id}/sso/groups", **capability(Permission.SSO.MANAGE))
@limiter.limit(SSO_ADMIN_READ_RATE_LIMIT)
async def list_seen_groups(
    request: Request,
    org_id: str,
    body: SeenGroupsRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Values people signed in with for a claim, and every list claim seen.

    A POST because a nested claim is a list of path segments.
    """
    await _require_org_admin(request, org_id, db)
    if not check_sso_available():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SSO is not available")
    return await anyio.to_thread.run_sync(_seen_groups, db, org_id, body.claim)


@router.post(
    "/organizations/{org_id}/sso/role-mapping/preview", **capability(Permission.SSO.MANAGE)
)
@limiter.limit(SSO_ADMIN_READ_RATE_LIMIT)
async def preview_role_mapping(
    request: Request,
    org_id: str,
    body: RoleMapping,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Who a mapping would change at their next sign-in."""
    await _require_org_admin(request, org_id, db)
    if not check_sso_available():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SSO is not available")
    return await anyio.to_thread.run_sync(_preview, db, org_id, body)


@router.get("/organizations/{org_id}/sso/providers", **capability(Permission.SSO.MANAGE))
@limiter.limit(SSO_ADMIN_READ_RATE_LIMIT)
async def list_sso_providers(
    request: Request,
    org_id: str,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """The identity providers Rhesis knows, for the admin UI."""
    await _require_org_admin(request, org_id, db)
    return provider_catalog()


@router.post("/organizations/{org_id}/sso/providers/detect", **capability(Permission.SSO.MANAGE))
@limiter.limit(SSO_ADMIN_READ_RATE_LIMIT)
async def detect_sso_provider(
    request: Request,
    org_id: str,
    body: DetectProviderRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Which provider an issuer URL belongs to, from the URL alone (no request is made)."""
    await _require_org_admin(request, org_id, db)
    return {"provider": detect_provider(body.issuer_url)}
