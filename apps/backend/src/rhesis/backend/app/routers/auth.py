import logging
from functools import partial
from typing import List, Optional
from urllib.parse import quote, urlparse

import anyio
import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from jwt import PyJWTError as JWTError
from pydantic import BaseModel, EmailStr, Field, ValidationError
from sqlalchemy.orm import Session
from starlette.responses import RedirectResponse

from rhesis.backend.app.auth.constants import OAUTH_REFRESH_CLIENT_PREFIX, AuthProviderType
from rhesis.backend.app.auth.disposable_email import DisposableEmailError
from rhesis.backend.app.auth.email_verification import (
    refuse_if_verification_lapsed,
    verification_lapsed,
)
from rhesis.backend.app.auth.password_policy import get_password_policy, validate_password
from rhesis.backend.app.auth.provider_hooks import apply_enrichers
from rhesis.backend.app.auth.providers import ProviderRegistry
from rhesis.backend.app.auth.refresh_token_utils import (
    create_refresh_token,
    refresh_token_user_id,
    revoke_all_for_user,
    verify_and_refresh_token,
)
from rhesis.backend.app.auth.session_invalidation import (
    invalidate_user_sessions,
    is_session_revoked,
)
from rhesis.backend.app.auth.session_utils import set_session_user
from rhesis.backend.app.auth.terms import (
    record_terms_acceptance,
    user_has_accepted_current_terms,
    user_has_prior_terms_acceptance,
)
from rhesis.backend.app.auth.token_utils import (
    EMAIL_VERIFICATION_EXPIRE_MINUTES,
    MAGIC_LINK_EXPIRE_MINUTES,
    ORGANIZATION_INVITATION_EXPIRE_MINUTES,
    PASSWORD_RESET_EXPIRE_MINUTES,
    create_auth_code,
    create_email_verification_token,
    create_magic_link_token,
    create_password_reset_token,
    create_session_token,
    get_secret_key,
    verify_auth_code,
    verify_email_flow_token,
    verify_jwt_token,
)
from rhesis.backend.app.auth.url_utils import (
    OAUTH_COOKIE_NAME,
    SSO_ORG_COOKIE_NAME,
    build_redirect_url,
    oauth_callback_base,
    require_bff,
    safe_return_path,
)
from rhesis.backend.app.auth.used_token_store import (
    TokenStoreUnavailableError,
    claim_token_jti,
)
from rhesis.backend.app.auth.user_utils import (
    RegistrationDisabledError,
    bound_token_current,
    drop_credentials_of_unverified_account,
    find_or_create_magic_link_user,
    find_or_create_user_from_auth,
    mark_user_joined_if_needed,
    require_current_user_or_token_without_context,
    require_interactive_user,
)
from rhesis.backend.app.config.settings import (
    get_auth_settings,
    get_frontend_settings,
    get_telemetry_settings,
)
from rhesis.backend.app.dependencies import (
    OffLoopSession,
    get_db_session,
    get_off_loop_db_session,
)
from rhesis.backend.app.error_handlers import PublicHTTPException, internal_error
from rhesis.backend.app.models.audit_capture import user_label
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.audit_events import (
    PASSWORD_CHANGED,
    PASSWORD_RESET,
    SIGNED_IN,
    SIGNED_OUT,
    record_audit_event,
    record_failed_refresh,
    record_failed_sign_in,
    record_user_event,
)
from rhesis.backend.app.utils.quick_start import is_quick_start_enabled
from rhesis.backend.app.utils.rate_limit import (
    AUTH_CHANGE_PASSWORD_LIMIT,
    AUTH_FORGOT_PASSWORD_LIMIT,
    AUTH_LOCAL_LOGIN_LIMIT,
    AUTH_LOGIN_EMAIL_LIMIT,
    AUTH_MAGIC_LINK_LIMIT,
    AUTH_MAGIC_LINK_VERIFY_LIMIT,
    AUTH_REFRESH_LIMIT,
    AUTH_REGISTER_LIMIT,
    AUTH_RESEND_VERIFICATION_LIMIT,
    AUTH_RESET_PASSWORD_LIMIT,
    AUTH_TERMS_STATUS_LIMIT,
    limiter,
)
from rhesis.backend.app.utils.redact import redact_email
from rhesis.backend.notifications.email.brand import OrganizationBrand
from rhesis.backend.notifications.email.organization_brand import load_organization_brand
from rhesis.backend.telemetry import (
    set_telemetry_enabled,
    track_user_activity,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["authentication"])


# =============================================================================
# Request/Response Models
# =============================================================================


class EmailLoginRequest(BaseModel):
    """Request body for email/password login."""

    email: EmailStr
    password: str = Field(..., min_length=1)


class EmailRegisterRequest(BaseModel):
    """Request body for email/password registration."""

    email: EmailStr
    password: str = Field(..., min_length=1)
    name: Optional[str] = None
    return_to: Optional[str] = None


class ProviderInfo(BaseModel):
    """Information about an authentication provider."""

    name: str
    display_name: str
    type: str  # 'oauth' or 'credentials'
    enabled: bool
    registration_enabled: Optional[bool] = None
    login_url: Optional[str] = None


class PasswordPolicyResponse(BaseModel):
    """Password policy exposed to frontend for client-side validation."""

    min_length: int
    max_length: int
    min_strength_score: int


class ProvidersResponse(BaseModel):
    """Response for /auth/providers endpoint."""

    providers: List[ProviderInfo]
    password_policy: PasswordPolicyResponse
    # Covers every self-sign-up path (password, magic link, OAuth first login).
    registration_enabled: bool = True
    quick_start: bool = False


class VerifyEmailRequest(BaseModel):
    """Request body for email verification."""

    token: str


class ResendVerificationRequest(BaseModel):
    """Request body for resending verification email."""

    email: EmailStr
    return_to: Optional[str] = None


class ForgotPasswordRequest(BaseModel):
    """Request body for forgot password."""

    email: EmailStr
    return_to: Optional[str] = None


class ResetPasswordRequest(BaseModel):
    """Request body for password reset."""

    token: str
    new_password: str = Field(..., min_length=1)


class ChangePasswordRequest(BaseModel):
    """Request body for authenticated password change/set."""

    current_password: Optional[str] = Field(
        None, description="Required when the user already has a password set."
    )
    new_password: str = Field(..., min_length=1)


class MagicLinkRequest(BaseModel):
    """Request body for magic link login."""

    email: EmailStr
    return_to: Optional[str] = None


class TermsStatusResponse(BaseModel):
    """Response for terms acceptance lookup."""

    terms_accepted: bool
    has_prior_acceptance: bool = False


class MagicLinkVerifyRequest(BaseModel):
    """Request body for magic link verification."""

    token: str


class AcceptInvitationRequest(BaseModel):
    """Request body for accepting an organization invitation."""

    token: str


class ExchangeCodeRequest(BaseModel):
    """Request body for exchanging an auth code for a session token."""

    code: str


class VerifyTokenRequest(BaseModel):
    """Request body for verifying a session token."""

    session_token: str
    return_to: str = "/home"


class RefreshTokenRequest(BaseModel):
    """Request body for refreshing an access token."""

    refresh_token: str


# =============================================================================
# Helper Functions
# =============================================================================


def get_callback_url(request: Request, provider: Optional[str] = None) -> str:
    """The OAuth redirect URI: ``<FRONTEND_URL>/api/backend/auth/callback``.

    It is on the frontend origin because the handshake cookie is; see
    ``oauth_callback_base`` for the loopback and HTTPS rules.
    """
    return f"{oauth_callback_base(request)}/auth/callback"


def _get_frontend_url() -> str:
    """Get the frontend URL for building email links."""
    return get_frontend_settings().url


def _get_email_service():
    """Lazily import and return the email service."""
    from rhesis.backend.notifications.email.service import EmailService

    return EmailService()


# --- Off-loop database work (see dependencies.get_off_loop_tenant_session) ---
# These run in a worker thread and return plain values, so nothing after the
# call can lazy-load back on the loop.


def _user_summary(user: User) -> dict:
    """The user block returned by the login endpoints."""
    return {
        "id": str(user.id),
        "email": user.email,
        "name": user.name,
        "organization_id": (str(user.organization_id) if user.organization_id else None),
    }


def _issue_login_tokens(db: Session, user: User) -> tuple[str, str, dict]:
    """Mint the session and refresh tokens.

    The commit lands before the caller mints the auth code, so the code is
    only ever handed out once the refresh token row is durable.
    """
    access_token = create_session_token(user)
    refresh_tok = create_refresh_token(db, str(user.id))
    db.commit()
    # After the commit, so a sign-in that failed to commit leaves no row.
    record_user_event(SIGNED_IN, user)
    return access_token, refresh_tok, _user_summary(user)


def _sign_in_new_user(db: Session, user: User) -> tuple[Optional[tuple[str, str]], dict]:
    """Tokens for a fresh sign-up, or ``None`` while the account waits for its email."""
    if verification_lapsed(user):
        db.commit()
        return None, _user_summary(user)
    access_token, refresh_tok, user_info = _issue_login_tokens(db, user)
    return (access_token, refresh_tok), user_info


def _authenticate_email_user(db: Session, provider, email: str, password: str) -> tuple[User, str]:
    """Verify email/password credentials and resolve the user row.

    Both halves block -- hashing on a core, psycopg on a socket -- so this is
    called through ``run_sync``.
    """
    auth_user = provider.authenticate_sync(email, password, db)
    user = find_or_create_user_from_auth(db, auth_user)
    refuse_if_verification_lapsed(user)
    return user, str(user.id)


def _load_registered_user(db: Session, email: str) -> tuple[User, str]:
    """Re-read the row ``EmailProvider.register`` just created."""
    from rhesis.backend.app.crud import user as user_crud

    user = user_crud.get_user_by_email(db, email)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="User creation failed",
        )

    return user, str(user.id)


#: A longer destination is left out: some mail programs cut long links.
MAX_EMAILED_RETURN_TO = 2000


def _sign_in_link(path: str, token: str, return_to: str | None) -> str:
    """The app link for an email, which also says where the person was going."""
    link = f"{_get_frontend_url()}{path}?token={token}"
    target = quote(safe_return_path(return_to, default=""), safe="")
    if not target or len(target) > MAX_EMAILED_RETURN_TO:
        return link
    return f"{link}&return_to={target}"


def _send_registration_emails(
    user_id: str, email: str, name: str | None, return_to: str | None = None
) -> None:
    """Verification mail for a fresh registration, best-effort.

    The welcome email is sent later, once org onboarding finishes (see
    ``_send_onboarding_emails_bg`` in the organization router).

    Takes plain values so it runs safely as a BackgroundTask after the
    response, with no ORM session access.
    """
    _send_verification_email_bg(user_id, email, name, return_to=return_to)


def _send_verification_email_bg(
    user_id: str,
    email: str,
    name: str | None,
    organization: OrganizationBrand | None = None,
    return_to: str | None = None,
) -> None:
    """Best-effort verification email, safe for BackgroundTasks."""
    try:
        token = create_email_verification_token(user_id, email)
        verification_url = _sign_in_link("/auth/verify-email", token, return_to)
        _get_email_service().send_verification_email(
            recipient_email=email,
            recipient_name=name,
            verification_url=verification_url,
            organization=organization,
        )
    except Exception as e:
        logger.warning("Failed to send verification email: %s", e)


def _send_password_reset_email_bg(
    user_id: str,
    email: str,
    name: str | None,
    organization: OrganizationBrand | None = None,
    return_to: str | None = None,
) -> None:
    """Best-effort password reset email, safe for BackgroundTasks."""
    try:
        token = create_password_reset_token(user_id, email)
        reset_url = _sign_in_link("/auth/reset-password", token, return_to)
        _get_email_service().send_password_reset_email(
            recipient_email=email,
            recipient_name=name,
            reset_url=reset_url,
            organization=organization,
        )
        logger.info("Password reset email sent to: %s", redact_email(email))
    except Exception as e:
        logger.warning("Failed to send password reset email: %s", e)


def _send_magic_link_email_bg(
    user_id: str,
    email: str,
    name: str | None,
    is_new_user: bool,
    organization: OrganizationBrand | None = None,
    return_to: str | None = None,
) -> None:
    """Best-effort magic-link email, safe for BackgroundTasks."""
    try:
        token = create_magic_link_token(user_id, email)
        magic_link_url = _sign_in_link("/auth/magic-link", token, return_to)
        _get_email_service().send_magic_link_email(
            recipient_email=email,
            recipient_name=name,
            magic_link_url=magic_link_url,
            is_new_user=is_new_user,
            organization=organization,
        )
        logger.info("Magic link email sent to: %s", redact_email(email))
    except Exception as e:
        logger.warning("Failed to send magic link email: %s", e)


def _complete_oauth_login(db: Session, auth_user) -> tuple[str, str, str, dict]:
    """Find or create the OAuth user and mint their tokens."""
    user = find_or_create_user_from_auth(db, auth_user)
    user_id = str(user.id)
    session_token = create_session_token(user)
    refresh_tok = create_refresh_token(db, user_id)
    db.commit()
    # After the commit, so a sign-in that failed to commit leaves no row.
    record_user_event(SIGNED_IN, user)
    return user_id, session_token, refresh_tok, _user_summary(user)


def _mark_email_verified(db: Session, email: str, sign_in: bool) -> Optional[tuple[str, str]]:
    """Flag the address as verified and, if ``sign_in``, mint tokens.

    Returns ``None`` when no tokens were minted, including when there is no such user.
    """
    from rhesis.backend.app.crud import user as user_crud

    user = user_crud.get_user_by_email(db, email)

    # Enumeration-safe: the caller reports success even if the user is gone.
    if not user:
        return None

    if not user.is_email_verified:
        user.is_email_verified = True
        logger.info("Email verified for user: %s", redact_email(user.email))

    if not sign_in:
        db.commit()
        return None

    access_token = create_session_token(user)
    refresh_tok = create_refresh_token(db, str(user.id))
    db.commit()
    # After the commit, so a sign-in that failed to commit leaves no row.
    record_user_event(SIGNED_IN, user)
    return access_token, refresh_tok


def _load_user_for_reset(db: Session, email: str) -> tuple[User, str, str]:
    """Load the user named by a password-reset token, with the policy context."""
    from rhesis.backend.app.crud import user as user_crud

    user = user_crud.get_user_by_email(db, email)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid reset token",
        )

    return user, user.email, user.name or ""


def _apply_password_reset(db: Session, user: User, new_password: str) -> None:
    """Store the new password. The reset link reached the inbox, so it also verifies the address."""
    if not user.is_email_verified:
        drop_credentials_of_unverified_account(db, user)
        user.is_email_verified = True
    # A reset is an account-recovery action, so also drop the user's long-lived
    # API tokens. A voluntary change (below) keeps them so SDK/CI keys survive.
    _store_new_password(db, user, new_password, PASSWORD_RESET, revoke_api_tokens=True)


def _store_new_password(
    db: Session,
    user: User,
    new_password: str,
    action: str,
    *,
    revoke_api_tokens: bool = False,
) -> str:
    """Hash and persist a new password and revoke every refresh token.

    Returns the user's email for logging. ``action`` is the audit action:
    ``password.reset`` or ``password.changed``. ``revoke_api_tokens`` also
    revokes the user's API tokens, for the reset path.
    """
    from rhesis.backend.app.crud.token import revoke_user_tokens
    from rhesis.backend.app.utils.encryption import hash_password

    user.password_hash = hash_password(new_password)
    # Preserve original provider_type — setting a password is additive,
    # not a provider migration. Users can log in via either method.
    if not user.provider_type:
        user.provider_type = AuthProviderType.EMAIL
    revoke_all_for_user(db, str(user.id))
    if revoke_api_tokens:
        revoke_user_tokens(db, user.id)
    record_user_event(action, user, db=db)
    db.commit()
    return user.email


def _load_user_for_password_change(
    db: Session, user_id, current_password: Optional[str]
) -> tuple[User, str, str]:
    """Load the authenticated user and check their current password, if they have one."""
    from rhesis.backend.app.utils.encryption import verify_password

    db_user = db.query(User).filter(User.id == user_id).first()
    if db_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if db_user.password_hash is not None:
        if not current_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is required.",
            )
        if not verify_password(current_password, db_user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Current password is incorrect.",
            )

    return db_user, db_user.email, db_user.name or ""


def _apply_password_change(db: Session, db_user: User, new_password: str) -> None:
    """Store the new password."""
    email = _store_new_password(db, db_user, new_password, PASSWORD_CHANGED)
    logger.info("Password changed for user: %s", redact_email(email))


def _issue_replacement_tokens(db: Session, db_user: User) -> tuple[str, str]:
    """Mint the caller's new session and refresh token after a password change."""
    session_token = create_session_token(db_user)
    refresh_tok = create_refresh_token(db, str(db_user.id))
    db.commit()
    return session_token, refresh_tok


def _consume_magic_link(db: Session, email: str) -> tuple[User, str]:
    """Mark the magic-link user verified and stamp their login."""
    from datetime import datetime, timezone

    from rhesis.backend.app.crud import user as user_crud

    user = user_crud.get_user_by_email(db, email)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid magic link",
        )

    # Mark email as verified (user clicked a link in their email)
    if not user.is_email_verified:
        drop_credentials_of_unverified_account(db, user)
        user.is_email_verified = True

    # Update last login and stamp first org join when applicable
    current_time = datetime.now(timezone.utc)
    user.last_login_at = current_time
    mark_user_joined_if_needed(user, when=current_time)
    db.commit()
    return user, str(user.id)


def _load_quick_start_user(db: Session) -> tuple[User, str]:
    """Load the Quick Start admin user."""
    from rhesis.backend.app.crud import user as user_crud

    user = user_crud.get_user_by_email(db, "admin@local.dev")

    if not user:
        # Public: the whole value of this 500 is the fix it names, and the global
        # handler logs it once as a warning.
        raise PublicHTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "QUICK START MODE user not found. "
                "Please ensure the database was initialized with init_local_user.sql"
            ),
        )

    return user, str(user.id)


# =============================================================================
# Provider Discovery Endpoint
# =============================================================================


def _resolve_org_by_id_or_slug(db: Session, org: str):
    """Resolve an organization by UUID or slug, returning ``None`` if not found.

    Both lookup keys live on core-managed columns of the
    :class:`~rhesis.backend.app.models.organization.Organization` model,
    so this helper has no EE-specific concerns. Slug comparison is
    case-insensitive to match the way SSO admins typically configure URLs.
    """
    from uuid import UUID as _UUID

    from rhesis.backend.app.models.organization import Organization

    try:
        _UUID(org)
        return db.query(Organization).filter(Organization.id == org).first()
    except ValueError:
        return db.query(Organization).filter(Organization.slug == org.lower()).first()


def _organization_or_none(db: Session, org: str):
    """A failed lookup must not take the sign-in page down."""
    try:
        return _resolve_org_by_id_or_slug(db, org)
    except Exception as exc:
        logger.warning(
            "Unexpected error resolving org %r for /auth/providers: %s", org, exc, exc_info=True
        )
        return None


def _remembered_providers(db: Session, providers: list[dict], org: str) -> list[dict]:
    """What the remembered organization adds. Its slug says whose sign-in it is, as nothing
    else on the page does."""
    organization = _organization_or_none(db, org)
    if organization is None:
        return []
    offered = {p["name"] for p in providers}
    added = [p for p in apply_enrichers(providers, organization) if p["name"] not in offered]
    if not organization.slug:
        return added
    return [{**p, "display_name": f"{p['display_name']} ({organization.slug})"} for p in added]


@router.get("/providers", response_model=ProvidersResponse)
def get_providers(
    request: Request,
    org: Optional[str] = None,
    db: Session = Depends(get_db_session),
):
    """
    Get list of enabled authentication providers.

    Returns information about all configured and enabled authentication
    providers. The frontend uses this to dynamically render login options.
    Includes password policy (min/max length) for client-side validation.

    When ``org`` is provided, the organisation is resolved by UUID or
    slug and passed to any provider enrichers registered via
    :func:`~rhesis.backend.app.auth.provider_hooks.register_provider_enricher`.
    EE features (SSO, etc.) plug in at this point — core has no
    feature-specific knowledge here.

    Without an organization, the one remembered from this browser's last SSO
    sign-in adds its providers. It never hides any, as the next person may use
    another way to sign in.
    """
    ProviderRegistry.initialize()
    providers = ProviderRegistry.get_provider_info()
    policy = get_password_policy()

    effective_org = org if org is not None else get_auth_settings().default_sso_organization
    remembered_org = request.cookies.get(SSO_ORG_COOKIE_NAME)
    if effective_org:
        providers = apply_enrichers(providers, _organization_or_none(db, effective_org))
    elif org is None and remembered_org:
        providers = providers + _remembered_providers(db, providers, remembered_org)
    else:
        providers = apply_enrichers(providers, None)

    return ProvidersResponse(
        providers=[ProviderInfo(**p) for p in providers],
        password_policy=PasswordPolicyResponse(
            min_length=policy.min_length,
            max_length=policy.max_length,
            min_strength_score=policy.min_strength_score,
        ),
        registration_enabled=get_auth_settings().registration_enabled,
        quick_start=is_quick_start_enabled(
            hostname=request.url.hostname,
            headers=dict(request.headers),
        ),
    )


@router.get("/terms-status", response_model=TermsStatusResponse)
@limiter.limit(AUTH_TERMS_STATUS_LIMIT)
def get_terms_status(
    request: Request,
    current_user: User = Depends(require_current_user_or_token_without_context),
):
    """
    Check whether the authenticated user has accepted the current T&C version.

    Used by onboarding step 0 to skip the checkbox for users who already accepted.
    """
    if user_has_accepted_current_terms(current_user):
        return TermsStatusResponse(
            terms_accepted=True,
            has_prior_acceptance=True,
        )
    return TermsStatusResponse(
        terms_accepted=False,
        has_prior_acceptance=user_has_prior_terms_acceptance(current_user),
    )


@router.post("/accept-terms")
def accept_terms(
    db: Session = Depends(get_db_session),
    current_user: User = Depends(require_current_user_or_token_without_context),
):
    """Record the authenticated user's acceptance of the current T&C version."""
    from sqlalchemy.orm.attributes import flag_modified

    from rhesis.backend.app.crud import user as user_crud

    user = user_crud.get_user_by_id(db, current_user.id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    record_terms_acceptance(user)
    flag_modified(user, "user_settings")
    db.commit()
    return {"success": True, "terms_accepted": True}


# =============================================================================
# OAuth Login Endpoints
# =============================================================================


@router.get("/login/{provider}")
async def login_with_provider(
    request: Request,
    provider: str,
    return_to: str = "/home",
):
    """
    Initiate OAuth login with a specific provider.

    Args:
        provider: Provider name (e.g., 'google', 'github')
        return_to: URL to redirect to after successful login
    """
    require_bff(request)
    ProviderRegistry.initialize()
    auth_provider = ProviderRegistry.get_provider(provider)

    if not auth_provider:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown authentication provider: {provider}",
        )

    if not auth_provider.is_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Authentication provider '{provider}' is not configured",
        )

    if not auth_provider.is_oauth:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Provider '{provider}' does not support OAuth login. Use POST /auth/login/email"
            ),
        )

    # Store session data for callback
    origin = request.headers.get("origin") or request.headers.get("referer")
    if origin:
        request.session["original_frontend"] = origin
    request.session["return_to"] = safe_return_path(return_to)
    request.session["auth_provider"] = provider

    callback_url = get_callback_url(request, provider)

    try:
        return await auth_provider.get_authorization_url(request, callback_url)
    except HTTPException:
        # A provider's own deliberate 400 -- "Google authentication is not
        # configured" -- must not be genericised into ours.
        raise
    except Exception as e:
        # A missing OAuth client, an unreachable IdP or a bug of ours: nothing
        # the caller sent is wrong, and the traceback is the point.
        raise internal_error(e, context=f"initiating OAuth login for provider {provider}") from e


@router.get("/callback")
async def auth_callback(request: Request, db: OffLoopSession = Depends(get_off_loop_db_session)):
    """
    Handle OAuth callback from any provider.

    This endpoint handles the callback from OAuth providers after the user
    has authenticated. It determines which provider initiated the flow
    from session data and completes the authentication.
    """
    require_bff(request)
    # Determine which provider initiated this callback
    provider_name = request.session.get("auth_provider")

    if not provider_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No authentication provider found in session",
        )

    ProviderRegistry.initialize()
    auth_provider = ProviderRegistry.get_provider(provider_name)

    if not auth_provider:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown authentication provider: {provider_name}",
        )

    try:
        # Authenticate with the provider
        auth_user = await auth_provider.authenticate(request)

        # Find or create the user and set up tokens, off the event loop
        _user_id, session_token, refresh_tok, user_info = await anyio.to_thread.run_sync(
            _complete_oauth_login, db, auth_user
        )

        # Track login activity
        if get_telemetry_settings().is_telemetry_enabled:
            set_telemetry_enabled(
                enabled=True,
                user_id=user_info["id"],
                org_id=user_info["organization_id"],
            )
            track_user_activity(
                event_type="login",
                session_id=request.session.get("_id"),
                login_method="oauth",
                auth_provider=provider_name,
            )

        # Determine redirect URL
        redirect_url = await build_redirect_url(request, session_token, refresh_tok)
        return RedirectResponse(url=redirect_url)

    except HTTPException:
        raise
    except RegistrationDisabledError:
        # A browser mid-redirect: send it to the page that explains invite-only.
        return RedirectResponse(url=f"{_get_frontend_url()}/auth/register", status_code=302)
    except DisposableEmailError as e:
        # Policy rejection, not a failure — already logged by the screener.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except ValidationError as e:
        # Pydantic's ValidationError is a ValueError too, but its text is our
        # schema plus the values it rejected -- masked, not handed back.
        raise internal_error(
            e, context=f"completing OAuth callback for provider {provider_name}"
        ) from e
    except ValueError as e:
        # `validate_and_normalize_email` rejecting the address the provider sent
        # is the one reason the user can act on ("Invalid email address: ...").
        logger.warning("OAuth callback rejected for provider %s: %s", provider_name, e)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    except Exception as e:
        raise internal_error(
            e, context=f"completing OAuth callback for provider {provider_name}"
        ) from e
    finally:
        # The handshake is over either way; the login lives in the auth code.
        # Emptying the session makes SessionMiddleware expire the cookie.
        request.session.clear()


# =============================================================================
# Email/Password Authentication Endpoints
# =============================================================================


@router.post("/login/email")
@limiter.limit(AUTH_LOGIN_EMAIL_LIMIT)
async def login_with_email(
    request: Request,
    body: EmailLoginRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """
    Authenticate with email and password.

    Returns a session token on successful authentication.
    """
    ProviderRegistry.initialize()
    email_provider = ProviderRegistry.get_provider("email")

    if not email_provider or not email_provider.is_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email/password authentication is not enabled",
        )

    try:
        # Verify the credentials and find/create the user (updates
        # last_login_at). Hashing and every query run in a worker thread.
        try:
            user, user_id = await anyio.to_thread.run_sync(
                _authenticate_email_user, db, email_provider, body.email, body.password
            )
        except HTTPException as exc:
            # A refused sign-in, not an internal error.
            if exc.status_code == status.HTTP_401_UNAUTHORIZED:
                await anyio.to_thread.run_sync(record_failed_sign_in, db, body.email)
            raise

        # Set up session and create tokens. The refresh token is wrapped
        # in a short-lived, single-use auth code so it never reaches the
        # browser: the client exchanges the code via NextAuth server-side.
        set_session_user(request, user_id)
        access_token, refresh_tok, user_info = await anyio.to_thread.run_sync(
            _issue_login_tokens, db, user
        )
        auth_code = await create_auth_code(access_token, refresh_tok)

        # Track login activity
        if get_telemetry_settings().is_telemetry_enabled:
            set_telemetry_enabled(
                enabled=True,
                user_id=user_id,
                org_id=user_info["organization_id"],
            )
            track_user_activity(
                event_type="login",
                session_id=request.session.get("_id"),
                login_method="email",
                auth_provider="email",
            )

        return {
            "success": True,
            "auth_code": auth_code,
            "user": user_info,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Email login error: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )


@router.post("/register")
@limiter.limit(AUTH_REGISTER_LIMIT)
async def register_with_email(
    request: Request,
    body: EmailRegisterRequest,
    background_tasks: BackgroundTasks,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """
    Register a new user with email and password.

    Returns a single-use auth code to sign in with, or ``verification_required`` when the
    account stays locked until its email is verified.
    """
    ProviderRegistry.initialize()
    email_provider = ProviderRegistry.get_provider("email")

    if not email_provider or not email_provider.is_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email/password authentication is not enabled",
        )

    # Import here to access the register method
    from rhesis.backend.app.auth.providers.email import EmailProvider

    if not isinstance(email_provider, EmailProvider):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Email provider configuration error",
        )

    try:
        # Register new user
        await email_provider.register(
            request,
            email=body.email,
            password=body.password,
            name=body.name,
            db=db,
        )

        # The user was already created in register(), so look them up
        user, user_id = await anyio.to_thread.run_sync(_load_registered_user, db, body.email)

        # Set up session and create tokens. Refresh token wrapped in a
        # single-use auth code (see /auth/login/email) so it stays out of
        # the browser.
        tokens, user_info = await anyio.to_thread.run_sync(_sign_in_new_user, db, user)
        if tokens:
            set_session_user(request, user_id)
            outcome = {"auth_code": await create_auth_code(*tokens)}
        else:
            outcome = {"verification_required": True}

        background_tasks.add_task(
            _send_registration_emails,
            user_info["id"],
            user_info["email"],
            user_info["name"],
            return_to=body.return_to,
        )

        # Track registration activity
        if get_telemetry_settings().is_telemetry_enabled:
            set_telemetry_enabled(
                enabled=True,
                user_id=user_id,
                org_id=user_info["organization_id"],
            )
            track_user_activity(
                event_type="registration",
                session_id=request.session.get("_id"),
                login_method="email",
                auth_provider="email",
            )

        return {"success": True, "user": user_info, **outcome}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Registration error: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration failed. Please try again.",
        )


# =============================================================================
# Email Verification Endpoints
# =============================================================================


async def _claim_verification_link(payload: dict) -> bool:
    """Whether this verification link may also sign the user in: its first use only.

    Verifying again is harmless, so a reused, legacy (no ``jti``) or unclaimable
    link still verifies the address; it just doesn't start a session.
    """
    jti = payload.get("jti")
    if not jti:
        return False
    try:
        return await claim_token_jti(jti, EMAIL_VERIFICATION_EXPIRE_MINUTES * 60)
    except TokenStoreUnavailableError:
        logger.warning("Token store unavailable; verifying email without signing in")
        return False


@router.post("/verify-email")
async def verify_email(
    body: VerifyEmailRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """
    Verify a user's email address using the token from the verification
    email.
    """
    payload = verify_email_flow_token(body.token, "email_verification")
    sign_in = await _claim_verification_link(payload)
    tokens = await anyio.to_thread.run_sync(_mark_email_verified, db, payload["email"], sign_in)

    # Enumeration-safe: return success even if user no longer exists
    if tokens is None:
        return {
            "success": True,
            "message": "Email verified successfully",
        }

    # Return a single-use auth code so the frontend can establish a
    # session without the refresh token ever touching the browser.
    access_token, refresh_tok = tokens
    auth_code = await create_auth_code(access_token, refresh_tok)

    return {
        "success": True,
        "message": "Email verified successfully",
        "auth_code": auth_code,
    }


@router.post("/resend-verification")
@limiter.limit(AUTH_RESEND_VERIFICATION_LIMIT)
def resend_verification(
    request: Request,
    body: ResendVerificationRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db_session),
):
    """
    Resend the verification email. Always returns 200 to prevent
    email enumeration.
    """
    from rhesis.backend.app.crud import user as user_crud

    user = user_crud.get_user_by_email(db, body.email)

    if user and not user.is_email_verified:
        background_tasks.add_task(
            _send_verification_email_bg,
            str(user.id),
            user.email,
            user.name,
            return_to=body.return_to,
            organization=load_organization_brand(db, user.organization_id),
        )

    # Always return success to prevent email enumeration
    return {
        "success": True,
        "message": ("If an account exists with that email, a verification link has been sent."),
    }


# =============================================================================
# Password Reset Endpoints
# =============================================================================


@router.post("/forgot-password")
@limiter.limit(AUTH_FORGOT_PASSWORD_LIMIT)
def forgot_password(
    request: Request,
    body: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db_session),
):
    """
    Request a password reset email. Always returns 200 to prevent
    email enumeration.
    """
    from rhesis.backend.app.crud import user as user_crud

    user = user_crud.get_user_by_email(db, body.email)

    if user:
        background_tasks.add_task(
            _send_password_reset_email_bg,
            str(user.id),
            user.email,
            user.name,
            return_to=body.return_to,
            organization=load_organization_brand(db, user.organization_id),
        )

    # Always return success to prevent email enumeration
    return {
        "success": True,
        "message": ("If an account exists with that email, a password reset link has been sent."),
    }


@router.post("/reset-password")
@limiter.limit(AUTH_RESET_PASSWORD_LIMIT)
async def reset_password(
    request: Request,
    body: ResetPasswordRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """
    Reset a user's password using the token from the reset email.
    Token is single-use: once used, it cannot be used again.
    """
    payload = verify_email_flow_token(body.token, "password_reset")
    jti = payload.get("jti")
    if not jti:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid reset token",
        )

    ttl_seconds = PASSWORD_RESET_EXPIRE_MINUTES * 60
    try:
        claimed = await claim_token_jti(jti, ttl_seconds)
    except TokenStoreUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable. Please try again later.",
        )
    if not claimed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token already used or expired",
        )

    user, email, name = await anyio.to_thread.run_sync(_load_user_for_reset, db, payload["email"])
    user_id = str(user.id)

    await validate_password(
        body.new_password,
        context={"email": email, "name": name},
    )
    await anyio.to_thread.run_sync(_apply_password_reset, db, user, body.new_password)
    await invalidate_user_sessions(user_id)

    logger.info("Password reset for user: %s", redact_email(email))

    return {
        "success": True,
        "message": "Password has been reset successfully",
    }


# =============================================================================
# Change Password (Authenticated)
# =============================================================================


@router.post("/change-password")
@limiter.limit(AUTH_CHANGE_PASSWORD_LIMIT)
async def change_password(
    request: Request,
    body: ChangePasswordRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
    current_user: User = Depends(require_interactive_user),
):
    """
    Change or set a password for the currently authenticated user.

    Users who already have a password must provide ``current_password``.
    Users without a password (OAuth, magic-link, SSO) can set one by
    omitting ``current_password``. Setting a password is additive -- it
    does not change the user's primary authentication provider.

    On success, every session and refresh token is revoked and the caller
    gets a fresh pair through ``auth_code`` so the current session survives.
    ``session_token`` is the same fresh access token, for older clients.
    """
    db_user, email, name = await anyio.to_thread.run_sync(
        _load_user_for_password_change, db, current_user.id, body.current_password
    )

    await validate_password(
        body.new_password,
        context={"email": email, "name": name},
    )

    await anyio.to_thread.run_sync(_apply_password_change, db, db_user, body.new_password)
    # Before minting, so the replacement token is not caught by the revocation.
    await invalidate_user_sessions(str(current_user.id))
    if "user_id" in request.session:
        # Keep the caller's own cookie session, like the token pair below.
        set_session_user(request, str(current_user.id))
    session_token, refresh_tok = await anyio.to_thread.run_sync(
        _issue_replacement_tokens, db, db_user
    )
    auth_code = await create_auth_code(session_token, refresh_tok)

    return {
        "success": True,
        "message": "Password updated successfully.",
        "session_token": session_token,
        "auth_code": auth_code,
    }


# =============================================================================
# Magic Link Endpoints
# =============================================================================

_MAGIC_LINK_SUCCESS_RESPONSE = {
    "success": True,
    "message": "A sign-in link has been sent to your email.",
}


@router.post("/magic-link")
@limiter.limit(AUTH_MAGIC_LINK_LIMIT)
def request_magic_link(
    request: Request,
    body: MagicLinkRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db_session),
):
    """
    Send a magic link email. Creates a new account if the email
    doesn't exist yet (unified sign-in / sign-up flow), unless
    AUTH_REGISTRATION_ENABLED is off: then only existing and invited
    accounts get a link.

    Returns 200 whether or not the account exists, to prevent email
    enumeration. The one exception is a disposable domain under
    AUTH_BLOCK_DISPOSABLE_EMAILS=enforce, which returns 400 on the
    sign-up branch — so for those domains, and only those, the response
    does reveal whether an account already exists.
    """
    try:
        user, is_new_user = find_or_create_magic_link_user(db, body.email)
    except DisposableEmailError as e:
        # A 400 does reveal that the address has no account yet, but only for
        # domains we are refusing to register anyway.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if user is None:
        return _MAGIC_LINK_SUCCESS_RESPONSE

    background_tasks.add_task(
        _send_magic_link_email_bg,
        str(user.id),
        user.email,
        user.name,
        is_new_user,
        organization=load_organization_brand(db, user.organization_id),
        return_to=body.return_to,
    )

    return _MAGIC_LINK_SUCCESS_RESPONSE


@router.post("/magic-link/verify")
@limiter.limit(AUTH_MAGIC_LINK_VERIFY_LIMIT)
async def verify_magic_link(
    request: Request,
    body: MagicLinkVerifyRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """
    Verify a magic link token and return a session token.
    Token is single-use: once used, it cannot be used again.
    """
    payload = verify_email_flow_token(body.token, "magic_link")
    jti = payload.get("jti")
    if not jti:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid magic link",
        )

    from datetime import datetime, timezone

    # Derive the jti TTL from the token's actual expiry so longer-lived
    # magic links (e.g. invitation emails) stay single-use for their
    # full lifetime, not just the default 15-minute window.
    exp = payload.get("exp")
    if exp is not None:
        remaining = int(exp - datetime.now(timezone.utc).timestamp())
        ttl_seconds = max(remaining, 60)
    else:
        ttl_seconds = MAGIC_LINK_EXPIRE_MINUTES * 60
    try:
        claimed = await claim_token_jti(jti, ttl_seconds)
    except TokenStoreUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable. Please try again later.",
        )
    if not claimed:
        # A replayed link: recorded against the account it was sent to.
        await anyio.to_thread.run_sync(
            partial(record_failed_sign_in, db, payload["email"], status_code=400)
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Link already used or expired",
        )

    user, user_id = await anyio.to_thread.run_sync(_consume_magic_link, db, payload["email"])

    # Set up session and create tokens. Refresh token wrapped in a
    # single-use auth code so it stays out of the browser.
    set_session_user(request, user_id)
    access_token, refresh_tok, user_info = await anyio.to_thread.run_sync(
        _issue_login_tokens, db, user
    )
    auth_code = await create_auth_code(access_token, refresh_tok)

    # Nudge the user to set a password if they have none and no external
    # auth provider (e.g. they clicked an invitation magic link).
    await anyio.to_thread.run_sync(_maybe_notify_password_not_set, db, user)

    # Track login activity
    if get_telemetry_settings().is_telemetry_enabled:
        set_telemetry_enabled(
            enabled=True,
            user_id=user_info["id"],
            org_id=user_info["organization_id"],
        )
        track_user_activity(
            event_type="login",
            session_id=request.session.get("_id"),
            login_method="magic_link",
            auth_provider="email",
        )

    return {
        "success": True,
        "auth_code": auth_code,
        "user": user_info,
    }


def _accept_invitation(db: Session, email: str, organization_id: str) -> tuple[User, str]:
    """Attach the invited account to the organization it accepted.

    This is the only place organization membership is granted for an invited
    existing account: ``POST /users/`` merely issues the invitation. Clicking
    the emailed link proves ownership of the address, so the account is marked
    verified here as the magic-link flow does.
    """
    from datetime import datetime, timezone

    from rhesis.backend.app.auth.org_membership_hook import on_user_org_assigned
    from rhesis.backend.app.crud import user as user_crud
    from rhesis.backend.app.database import set_session_variables
    from rhesis.backend.app.models.organization import Organization

    user = user_crud.get_user_by_email(db, email)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid invitation",
        )

    # Already in an org: a second use of the same link lands here (the first use
    # set the org), as does an account that joined elsewhere meanwhile. This is
    # the deterministic single-use guard beyond the jti claim.
    if user.organization_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This account already belongs to an organization.",
        )

    organization = db.query(Organization).filter(Organization.id == organization_id).first()
    if organization is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This invitation is no longer valid.",
        )

    current_time = datetime.now(timezone.utc)
    if not user.is_email_verified:
        drop_credentials_of_unverified_account(db, user)
        user.is_email_verified = True
    user.organization_id = organization.id
    user.last_login_at = current_time
    db.flush()

    # organization_member RLS needs the org bound explicitly on this
    # unauthenticated session (mirrors the onboarding attach in the users router).
    set_session_variables(db, str(organization.id), str(user.id))
    on_user_org_assigned(db, user.id, organization.id)
    mark_user_joined_if_needed(user, when=current_time)
    db.commit()
    return user, str(user.id)


@router.post("/accept-invitation")
@limiter.limit(AUTH_MAGIC_LINK_VERIFY_LIMIT)
async def accept_invitation(
    request: Request,
    body: AcceptInvitationRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Join the organization named in an invitation token.

    The token is proof the invitee controls the mailbox it was sent to, so
    consuming it both records their acceptance and signs them in. Single-use
    and expiring.
    """
    payload = verify_email_flow_token(body.token, "organization_invitation")
    jti = payload.get("jti")
    organization_id = payload.get("organization_id")
    email = payload.get("email")
    if not jti or not organization_id or not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid invitation",
        )

    from datetime import datetime, timezone

    # Derive the jti TTL from the token's own expiry so the single-use mark
    # lives exactly as long as the invitation can be accepted.
    exp = payload.get("exp")
    if exp is not None:
        remaining = int(exp - datetime.now(timezone.utc).timestamp())
        ttl_seconds = max(remaining, 60)
    else:
        ttl_seconds = ORGANIZATION_INVITATION_EXPIRE_MINUTES * 60
    try:
        claimed = await claim_token_jti(jti, ttl_seconds)
    except TokenStoreUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable. Please try again later.",
        )
    if not claimed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation already used or expired",
        )

    user, user_id = await anyio.to_thread.run_sync(_accept_invitation, db, email, organization_id)

    # Set up session and tokens exactly as the magic-link flow does.
    set_session_user(request, user_id)
    access_token, refresh_tok, user_info = await anyio.to_thread.run_sync(
        _issue_login_tokens, db, user
    )
    auth_code = await create_auth_code(access_token, refresh_tok)

    await anyio.to_thread.run_sync(_maybe_notify_password_not_set, db, user)

    return {
        "success": True,
        "auth_code": auth_code,
        "user": user_info,
    }


_EMAIL_PROVIDER_TYPES = {None, "email"}


def _maybe_notify_password_not_set(db: Session, user) -> None:
    """Send a one-time "set your password" notification if the user needs one.

    Fires when the user has no password_hash and no external auth provider
    (OAuth/SSO). Skips silently if a notification for this event already
    exists for the user so they are not nagged on every magic-link sign-in.
    """
    if user.password_hash:
        return
    provider = getattr(user, "provider_type", None)
    if provider is not None:
        provider = provider.value if hasattr(provider, "value") else str(provider)
    if provider not in _EMAIL_PROVIDER_TYPES:
        return

    from sqlalchemy import text

    from rhesis.backend.app.database import set_session_variables
    from rhesis.backend.app.models.enums import NotificationEventType
    from rhesis.backend.app.models.notification import Notification
    from rhesis.backend.app.services.notification import RenderedNotification, notify

    if not user.organization_id:
        return

    # Captured so the scope set below can be put back. set_session_variables
    # records it under _tenant_vars, and the after_begin listener re-applies
    # that to every later transaction on this session, so without a restore the
    # scope would outlive this function and silently follow the caller.
    previous_scope = db.execute(
        text(
            "SELECT current_setting('app.current_organization', true),"
            " current_setting('app.current_user', true),"
            " current_setting('app.current_project', true)"
        )
    ).one()

    try:
        # Magic-link verification runs unauthenticated, so no tenant GUC is
        # bound yet. Without one the notification INSERT trips tenant_isolation
        # and the nudge is silently dropped by the except below. The link is
        # already verified at this point, so scoping to the user's own org is
        # the identity we just established.
        set_session_variables(db, str(user.organization_id), str(user.id))

        already_sent = (
            db.query(Notification.id)
            .filter(
                Notification.user_id == user.id,
                Notification.event_type == NotificationEventType.Account.PASSWORD_NOT_SET.value,
            )
            .first()
        )
        if already_sent:
            return

        notify(
            db,
            event_type=NotificationEventType.Account.PASSWORD_NOT_SET,
            rendered=RenderedNotification(
                title="Set a password",
                body="Set a password so you can sign in anytime without a magic link.",
            ),
            user_id=str(user.id),
            organization_id=str(user.organization_id),
        )
        db.commit()
    except Exception:
        logger.warning("Failed to send password-not-set notification for user %s", user.id)
        # Without this a partial flush would leave the session in a failed
        # transaction for the rest of the request, turning a skipped nudge into
        # a broken sign-in.
        db.rollback()
    finally:
        # Safe to re-apply here because the work above has either committed or
        # rolled back, so nothing is pending (see the GUC reset ordering
        # invariant in apps/backend/AGENTS.md).
        set_session_variables(
            db,
            previous_scope[0] or "",
            previous_scope[1] or "",
            previous_scope[2] or "",
        )


# =============================================================================
# Auth Code Exchange Endpoint
# =============================================================================


@router.post("/exchange-code")
async def exchange_code(body: ExchangeCodeRequest):
    """
    Exchange a short-lived auth code for access + refresh tokens.

    Used by the frontend after OAuth callback redirect.
    The redirect URL contains a 60-second auth code (JWT)
    instead of the long-lived tokens, limiting exposure
    in browser history and server logs.
    """
    tokens = await verify_auth_code(body.code)
    return tokens


# =============================================================================
# Token Refresh Endpoint
# =============================================================================


#: Single response detail used for every 401 emitted by /auth/refresh.
#: We deliberately do not vary the string by failure reason because the
#: variants ("token not found" / "token expired" / "reuse detected" /
#: "user inactive" / "wrong client secret") would each be an oracle a
#: caller with a stolen refresh token could probe to learn whether the
#: token ever existed, whether they tripped reuse detection, etc.
#: Distinct reasons are still recorded in structured logs and the audit
#: trail; only the HTTP body is uniform.
_REFRESH_INVALID_DETAIL = "Invalid refresh token"


def _refresh_invalid() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=_REFRESH_INVALID_DETAIL,
    )


def _refresh_refused(user: Optional[User]) -> HTTPException:
    """The uniform 401, recorded in the audit log when the token names an account."""
    if user is not None:
        record_failed_refresh(user)
    return _refresh_invalid()


def _refresh_token_owner(db: Session, raw_token: str) -> Optional[User]:
    """The account a rejected refresh token belongs to. Only for the audit entry, so best effort."""
    from rhesis.backend.app.crud import user as user_crud

    try:
        user_id = refresh_token_user_id(db, raw_token)
        return user_crud.get_user(db, str(user_id)) if user_id else None
    except Exception:
        logger.exception("Could not look up the account for a refused refresh")
        return None


@router.post("/refresh")
@limiter.limit(AUTH_REFRESH_LIMIT)
def refresh_tokens(
    body: RefreshTokenRequest,
    request: Request,
    db: Session = Depends(get_db_session),
):
    """Exchange a valid refresh token for a fresh access token.

    The refresh behaviour depends on the token's client binding:

    - **UI / SSO tokens** (``client_id`` IS NULL) are **not rotated**.
      A fresh short-lived session JWT is minted and the *same* refresh
      token is returned with its expiry slid forward. Browser sessions
      run through NextAuth, whose refresh runs inside Next.js React
      Server Component renders that cannot persist a rotated cookie;
      rotating there revoked the in-use token and forced spurious
      logouts. A stable token keeps refresh idempotent under concurrent
      renders / tabs. It stays revocable on logout, honours the
      ``is_active`` kill switch below, and hard-expires after
      ``REFRESH_TOKEN_EXPIRE_DAYS`` of inactivity.

    - **Token-exchange tokens** (rows with a non-null ``client_id``)
      keep **per-use rotation with reuse detection** and additional
      checks (the confidential client persists the rotated token
      itself, so the NextAuth limitation does not apply):

      * HTTP Basic ``Authorization`` is **required** -- the same
        AuthClient that minted the refresh token must re-authenticate
        to use it. Without this, a stolen refresh token alone would be
        sufficient to mint new access tokens.
      * The Basic credential's client_id must match the refresh token
        row's ``client_id``. Mismatch is an attempted lateral move.
      * The minted access token preserves the original
        ``azp`` / ``aud`` / ``scope`` / ``epoch`` so that scope cannot
        escalate across rotation and revocation via ``token_epoch``
        keeps applying to refreshed tokens.

    The bound user MUST still be active regardless of path. A disabled
    user's refresh token is rejected even if everything else is valid --
    otherwise ``DELETE /users/{id}`` (or the soft-disable equivalent)
    would not actually cut access until the access token expired.

    Every 401 returns the same generic detail string regardless of the
    underlying reason; differentiating them in the response body would
    let a caller with a stolen token probe whether the token ever
    existed, whether they tripped reuse detection, etc. Detailed
    reasons go to structured logs and the audit stream.
    """
    from rhesis.backend.app.auth.refresh_client_hook import (
        get_refresh_client_minter,
    )
    from rhesis.backend.app.crud import user as user_crud

    # ``verify_and_refresh_token`` raises HTTPException with variant
    # detail strings (kept for backward compatibility with other call
    # sites). For /auth/refresh we replace the response body with the
    # uniform "invalid" string while still letting the function's
    # structured logs capture the precise reason.
    try:
        token_row, refresh_to_return = verify_and_refresh_token(db, body.refresh_token)
    except HTTPException as exc:
        # Keep 503 / 5xx as-is (those aren't oracles); collapse 401s.
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            raise _refresh_refused(_refresh_token_owner(db, body.refresh_token)) from exc
        raise

    user = user_crud.get_user(db, str(token_row.user_id))
    if not user:
        # User vanished between mint and refresh (unusual; would
        # require the user to be hard-deleted). Same uniform 401.
        logger.warning(
            "Refresh: user %s for token family %s no longer exists",
            token_row.user_id,
            token_row.family_id,
        )
        raise _refresh_invalid()

    # is_active is the operator-facing kill switch. Honouring it on
    # refresh closes the gap between "admin disabled this user" and
    # "all of that user's sessions actually stop working".
    if not getattr(user, "is_active", True):
        logger.warning(
            "Refresh: rejected for inactive user %s (family %s)",
            token_row.user_id,
            token_row.family_id,
        )
        raise _refresh_refused(user)

    # Ends browser sessions that outlive the verification deadline.
    if verification_lapsed(user):
        logger.info("Refresh: rejected for user %s with unverified email", token_row.user_id)
        raise _refresh_refused(user)

    # Token-exchange-issued tokens carry a client binding that the
    # refresh request MUST re-prove. The check itself lives in EE
    # (because AuthClient is an EE concept) and is invoked here via
    # a hook the EE bootstrap registers. UI / SSO refresh tokens
    # have NULL client_id and skip the hook entirely.
    # An app's sign-in refreshes only at /oauth/token, which re-checks its grant.
    if (token_row.client_id or "").startswith(OAUTH_REFRESH_CLIENT_PREFIX):
        raise _refresh_refused(user)

    if token_row.client_id is not None:
        minter = get_refresh_client_minter()
        if minter is None:
            # A token-exchange-issued refresh exists in the DB but the
            # EE module is not loaded -- inconsistent deployment state.
            # Fail closed with 503; do not silently fall back to the
            # unbound minter, which would erase the client binding.
            logger.error(
                "Refresh token client_id=%s presented but EE refresh hook "
                "is not registered; rejecting",
                token_row.client_id,
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Token refresh temporarily unavailable",
            )
        try:
            access_token = minter(db, request, token_row, user)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_401_UNAUTHORIZED:
                raise _refresh_refused(user) from exc
            raise
    else:
        access_token = create_session_token(user)
    db.commit()

    return {
        "access_token": access_token,
        "refresh_token": refresh_to_return,
        "token_type": "bearer",
    }


# =============================================================================
# Session Management Endpoints
# =============================================================================


def _revoke_cookie_session_on_logout(
    db: Session, cookie_user_id: str | None, jwt_user_id: str | None
) -> None:
    """Invalidate the backend cookie session's user on a browser logout.

    A browser logout carries only the Starlette session cookie, no bearer token,
    so the JWT branch never runs for it. Setting the revocation mark here ends a
    copy of the cookie everywhere, the way a JWT logout already does. Skipped when
    the JWT branch already handled this user.
    """
    if not cookie_user_id or cookie_user_id == jwt_user_id:
        return
    try:
        logger.info(f"Logout called for user {cookie_user_id} via session cookie")
        revoke_all_for_user(db, cookie_user_id)
        db.commit()
        # This sync route runs in a worker thread; the Redis client lives on the loop.
        anyio.from_thread.run(invalidate_user_sessions, cookie_user_id)
    except Exception:
        logger.exception("Error invalidating cookie session on logout")


@router.get("/logout")
def logout(
    request: Request,
    post_logout: bool = False,
    session_token: str | None = None,
    db: Session = Depends(get_db_session),
):
    """Log out the user and clear their session"""
    # Read the cookie session's user before clearing, so a browser logout (cookie
    # only, no bearer token) can still revoke it everywhere.
    cookie_user_id = request.session.get("user_id")
    jwt_logged_out_user_id: str | None = None
    # Clear session data
    request.session.clear()

    # The browser never holds the access token (BFF pattern), so explicit
    # sign-outs arrive through the frontend proxy with the token in the
    # Authorization header instead of the query string. Fall back to it so
    # those logouts still revoke the refresh-token family.
    if not session_token:
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            session_token = auth_header[7:]

    # If session token is provided, invalidate sessions + refresh tokens
    if session_token:
        try:
            secret_key = get_secret_key()
            payload = verify_jwt_token(session_token, secret_key)
            user_info = payload.get("user", {})
            # Only a person's own sign-in may sign them out everywhere, never an app's token.
            user_id = None if "azp" in payload else user_info.get("id")

            if user_id:
                logger.info(f"Logout called for user {user_id} via JWT token")
                jwt_logged_out_user_id = user_id

                # Invalidate all sessions and refresh tokens
                revoke_all_for_user(db, user_id)
                org_id = user_info.get("organization_id")
                db.commit()
                # This sync route runs in a worker thread; the Redis client lives on the loop.
                anyio.from_thread.run(invalidate_user_sessions, user_id)
                # On its own session, after the revocation commits: a failed audit write
                # must not undo a logout.
                record_audit_event(
                    SIGNED_OUT,
                    org_id,
                    actor_id=user_id,
                    actor_label=user_label(user_info.get("name"), user_info.get("email")),
                    resource_id=user_id,
                    resource_label=user_info.get("email"),
                )

                # Bust the permission cache so a re-login always gets fresh
                # permissions (role changes take effect immediately after next login).
                if org_id:
                    from uuid import UUID as _UUID

                    from rhesis.backend.app.services.permission_cache import (
                        get_permission_cache,
                    )

                    try:
                        get_permission_cache().bust_user(_UUID(user_id), _UUID(org_id))
                    except Exception as cache_err:
                        logger.warning("Failed to bust permission cache on logout: %s", cache_err)

                # Track logout activity
                if get_telemetry_settings().is_telemetry_enabled:
                    org_id = user_info.get("organization_id")
                    set_telemetry_enabled(
                        enabled=True,
                        user_id=str(user_id),
                        org_id=str(org_id) if org_id else None,
                    )
                    track_user_activity(
                        event_type="logout",
                        session_id=request.session.get("_id"),
                    )

        except JWTError as e:
            logger.warning(f"Invalid session token during logout: {str(e)}")
        except Exception as e:
            logger.error(f"Error processing logout: {str(e)}")

    _revoke_cookie_session_on_logout(db, cookie_user_id, jwt_logged_out_user_id)

    # Create response with cookie clearing headers
    accept_header = request.headers.get("accept", "")
    frontend_url = get_frontend_settings().url

    # Check if this is an API call (from frontend middleware)
    if "application/json" in accept_header or "api" in request.url.path:
        response = JSONResponse(content={"success": True, "message": "Logged out successfully"})
    else:
        # Redirect to frontend home page
        return_to_url = frontend_url + "/"
        response = RedirectResponse(url=return_to_url)

    # Clear the OAuth handshake cookie, which the BFF passes back to the
    # frontend origin. Both Secure variants, so the clear matches however it
    # was set (https_only follows the FRONTEND_URL scheme); the other is a no-op.
    for secure in (False, True):
        response.set_cookie(
            key=OAUTH_COOKIE_NAME,
            value="",
            max_age=0,
            expires=0,
            path="/",
            httponly=True,
            secure=secure,
            samesite="lax",
        )

    logger.info("Logout completed, cookies cleared")
    return response


@router.post("/verify")
async def verify_auth(
    request: Request,
    body: VerifyTokenRequest,
    secret_key: str = Depends(get_secret_key),
):
    """Verify JWT session token and return user info"""
    session_token = body.session_token
    return_to = body.return_to

    try:
        payload = verify_jwt_token(session_token, secret_key)

        # Check if the session was invalidated (user logged out)
        user_id = payload.get("user", {}).get("id")
        iat = payload.get("iat")

        if user_id and iat and payload.get("type") == "session":
            if await is_session_revoked(user_id, iat):
                logger.info(f"Session for user {user_id} was invalidated (logged out)")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Session has been invalidated",
                )
        if not await anyio.to_thread.run_sync(bound_token_current, payload):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

        return {
            "authenticated": True,
            "user": payload["user"],
            "return_to": return_to,
        }

    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has expired")
    except JWTError as e:
        # A malformed, tampered or stale token is the caller's problem, not a
        # server fault to page anyone about.
        logger.warning("JWT verification failed: %s", e)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from e
    except HTTPException:
        raise
    except Exception as e:
        # With the stack, unlike the branch above: this one cannot tell a bad
        # token from a bug of ours.
        logger.warning("Unexpected error verifying token: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication failed"
        ) from e


# =============================================================================
# Demo and Quick Start Endpoints
# =============================================================================


@router.post("/local-login")
@limiter.limit(AUTH_LOCAL_LOGIN_LIMIT)
async def local_login(request: Request, db: OffLoopSession = Depends(get_off_loop_db_session)):
    """
    Quick Start mode authentication endpoint.

    ⚠️ WARNING: This endpoint is for QUICK START ONLY!
    It bypasses normal authentication and logs in as the default admin@local.dev user.
    """
    from rhesis.backend.app.utils.quick_start import is_quick_start_enabled

    # Through the BFF the request host is the backend's; the browser's is forwarded.
    forwarded_host = request.headers.get("x-forwarded-host")
    hostname = urlparse(f"//{forwarded_host}").hostname if forwarded_host else request.url.hostname
    if not is_quick_start_enabled(hostname=hostname, headers=dict(request.headers)):
        logger.warning("Attempted to use /auth/local-login but Quick Start mode is not enabled")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Quick Start mode is not enabled. "
                "This endpoint is only available in Quick Start / local deployment."
            ),
        )

    logger.warning("⚠️  QUICK START MODE LOGIN - Bypassing authentication!")
    logger.warning("⚠️  This should NEVER be used in production!")

    user, user_id = await anyio.to_thread.run_sync(_load_quick_start_user, db)

    set_session_user(request, user_id)
    access_token, refresh_tok, user_info = await anyio.to_thread.run_sync(
        _issue_login_tokens, db, user
    )
    auth_code = await create_auth_code(access_token, refresh_tok)

    logger.info(
        "QUICK START MODE login successful for user: %s",
        redact_email(user_info["email"]),
    )

    if get_telemetry_settings().is_telemetry_enabled:
        set_telemetry_enabled(
            enabled=True,
            user_id=user_info["id"],
            org_id=user_info["organization_id"],
        )
        track_user_activity(
            event_type="login",
            session_id=request.session.get("_id"),
            login_method="local_dev",
            auth_provider="local",
        )

    return {
        "success": True,
        "auth_code": auth_code,
        "user": user_info,
        "message": ("QUICK START MODE login - Not for production use!"),
    }
