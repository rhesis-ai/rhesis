import logging
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.email_verification import require_verified_email
from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.quota_gates import require_quota
from rhesis.backend.app.auth.rbac import authorize, denial
from rhesis.backend.app.auth.user_utils import (
    is_interactive_request,
    require_current_user_or_token,
    require_current_user_or_token_without_context,
)
from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.crud import user as user_crud
from rhesis.backend.app.dependencies import (
    get_db_session,
    get_tenant_context,
    get_tenant_db_session,
)
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.routers.auth import create_session_token
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.polyphemus import (
    PolyphemusAccessRequest,
    PolyphemusAccessResponse,
)
from rhesis.backend.app.schemas.user import (
    OnboardingStatus,
    UserSettingsOutput,
    UserSettingsRead,
    UserSettingsUpdate,
)
from rhesis.backend.app.services import onboarding as onboarding_service
from rhesis.backend.app.services import polyphemus as polyphemus_service
from rhesis.backend.app.services.usage_notifications import notify_stock_crossing
from rhesis.backend.app.utils.database_exceptions import handle_database_exceptions
from rhesis.backend.app.utils.decorators import with_count_header
from rhesis.backend.app.utils.model_errors import ModelConfigurationError
from rhesis.backend.app.utils.rate_limit import (
    INVITATION_RATE_LIMIT,
    get_user_identifier,
    limiter,
)
from rhesis.backend.app.utils.user_model_utils import MODEL_PURPOSES, check_model_fits_purpose
from rhesis.backend.app.utils.validation import validate_and_normalize_email
from rhesis.backend.notifications import email_service
from rhesis.backend.notifications.email.organization_brand import load_organization_brand

logger = logging.getLogger(__name__)

# Temporary product/API restriction (see PR: disable default embedding model changes):
# Traces and some other embeddables have no user, so a per-user embedding default cannot
# be resolved consistently everywhere. Until we model defaults for user-less entities,
# block *changes* to models.embedding via PATCH /users/settings. Stored values and GET are
# unchanged; org onboarding may still set embedding server-side—align separately if needed.


def _settings_patch_forbids_embedding_update(settings_dict: dict) -> bool:
    """True if the client explicitly tried to update models.embedding (PATCH must reject)."""
    models = settings_dict.get("models")
    return isinstance(models, dict) and "embedding" in models


def _refuse_unfit_model_defaults(db: Session, settings_dict: dict, organization_id: str) -> None:
    """422 when a default is set to a model kind its purpose can't use (e.g. Jev for generation)."""
    models_patch = settings_dict.get("models")
    if not isinstance(models_patch, dict):
        return
    for purpose in MODEL_PURPOSES:
        model_id = (models_patch.get(purpose) or {}).get("model_id")
        if not model_id:
            continue
        try:
            check_model_fits_purpose(db, model_id, organization_id, purpose)
        except ModelConfigurationError as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
            ) from e


def _require_person_or_capability(request: Request, current_user: User, db: Session) -> None:
    """A person changes their own account whatever their role; a key needs the capability,
    so a read-only one can't."""
    if is_interactive_request(request):
        return
    principal = resolve_principal_from_request(current_user, request)
    if not authorize(principal, Permission.Member.UPDATE, project_id=None, db=db):
        raise denial(
            Permission.Member.UPDATE,
            request,
            current_user,
            f"Permission denied: {Permission.Member.UPDATE}",
            headers={"X-Accepted-Permissions": str(Permission.Member.UPDATE)},
        )


def _org_sso_enabled(organization) -> bool:
    """True when *organization* signs its users in through an identity provider.

    Drives the invitation email's sign-in instructions: an SSO org's users have
    no Rhesis password, so telling them to sign in with an email address sends
    them down a path that cannot work.

    Both halves matter. ``sso_config.enabled`` is the org's own switch, and the
    SSO feature must also be licensed — an unlicensed org keeps its stored
    config but the SSO routes 404, so the link would be a dead end.

    Reads the ``sso_config`` column and the core feature registry rather than
    EE's ``_get_sso_config``: this module is core and must not import EE (the
    ``community-boundary`` CI job).
    """
    if organization is None:
        return False

    config = organization.sso_config
    if not isinstance(config, dict) or not config.get("enabled"):
        return False

    from rhesis.backend.app.features import FeatureName, FeatureRegistry

    return FeatureRegistry.is_available(FeatureName.SSO, organization)


def _user_settings_permitted_actions(
    request: Request,
    current_user: User,
    db: Session,
) -> list[str]:
    """Resolve self-service affordances broadcast on GET /users/settings."""
    principal = resolve_principal_from_request(current_user, request)
    actions: list[str] = []
    if authorize(principal, Permission.Polyphemus.REQUEST, project_id=None, db=db):
        actions.append(str(Permission.Polyphemus.REQUEST))
    return actions


def _user_settings_read_payload(
    db_user: models.User,
    request: Request,
    current_user: User,
    db: Session,
) -> dict:
    return {
        **db_user.user_settings,
        "is_verified": db_user.is_verified,
        "permitted_actions": _user_settings_permitted_actions(request, current_user, db),
        "has_password": db_user.password_hash is not None,
        "provider_type": db_user.provider_type,
        "email": db_user.email,
        "name": db_user.name,
        "given_name": db_user.given_name,
        "family_name": db_user.family_name,
        "picture": db_user.picture,
    }


def _build_invitation_accept_url(user: User, organization_id) -> str:
    """Mint an invitation token for *user* and build the accept link for the email.

    The token carries the target *organization_id*; the invited person joins only
    by opening this link from their own mailbox (see POST /auth/accept-invitation).
    """
    from rhesis.backend.app.auth.token_utils import create_organization_invitation_token
    from rhesis.backend.app.config.settings import get_frontend_settings

    token = create_organization_invitation_token(
        user_id=str(user.id),
        email=user.email,
        organization_id=str(organization_id),
    )
    fe_url = get_frontend_settings().url
    return f"{fe_url.rstrip('/')}/auth/accept-invitation?token={token}"


router = RhesisRouter(
    prefix="/users",
    tags=["users"],
    responses={404: {"description": "Not found"}},
    resource="member",
)


@router.post("/", response_model=schemas.User)
@limiter.limit(INVITATION_RATE_LIMIT, key_func=get_user_identifier)
@handle_database_exceptions(
    entity_name="user", custom_unique_message="User with this email already exists"
)
def create_user(
    request: Request,
    user: schemas.UserCreate,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token_without_context),
    # Gates both inviting and re-inviting -- each consumes a seat, since
    # count_org_seats counts every row carrying this organization_id and a
    # re-invite reassigns one. Safe despite @handle_database_exceptions'
    # bare `except Exception`: dependencies resolve before the route body
    # runs, so QuotaExceededError never passes through the decorator and
    # reaches the global 402 handler in main.py intact.
    _quota_gate: Organization = Depends(require_quota(QuotaResource.SEATS)),
):
    # An invite mails someone else, so an unverified address can't send one.
    if user.send_invite:
        require_verified_email(current_user)

    # Set the organization_id from the current user
    user.organization_id = current_user.organization_id

    # Validate, normalize, and verify the email domain can receive mail
    try:
        normalized_email = validate_and_normalize_email(user.email, check_deliverability=True)
        user.email = normalized_email
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # The invited person joins only by accepting; nothing below attaches an
    # account to the org on its own. For an existing org-less account we issue
    # an invitation and hand its accept link to the email block below.
    invitation_action_url = None

    # Check for existing user with the same email
    existing_user = user_crud.get_user_by_email(db, user.email)
    if existing_user:
        # User already exists - check if they can be re-invited
        if existing_user.organization_id is not None:
            # User belongs to another organization
            raise HTTPException(
                status_code=409,
                detail="This user already belongs to an organization. "
                "They must leave their current organization before joining yours.",
            )

        # User exists but has no organization (previously left/removed). Attaching
        # them by email alone would pull the account in without its owner's say-so,
        # so instead invite them: membership is granted only when they accept from
        # their own mailbox (POST /auth/accept-invitation). The profile fields are
        # not overwritten here — that is the invited person's own account to edit.
        created_user = existing_user
        send_invite = user.send_invite
        if send_invite:
            invitation_action_url = _build_invitation_accept_url(
                existing_user, current_user.organization_id
            )
    else:
        # New user - create them
        # Extract send_invite flag before creating user (since it's not part of the model)
        send_invite = user.send_invite

        # Create the user (crud function will automatically exclude send_invite)
        created_user = user_crud.create_user(db=db, user=user)
        # Only brand-new users; rejoining users are never asked
        onboarding_service.mark_profile_survey_pending(created_user)

    # Note: new users are NOT auto-enrolled in any projects.
    # An admin must explicitly add them via the project Members tab.
    # This enforces real project-level isolation going forward.

    # Send invitation email if requested
    if send_invite and email_service.is_configured:
        try:
            logger.info(f"Sending invitation email to {created_user.email}")

            # Get organization information for the email
            organization = None
            if current_user.organization_id:
                organization = (
                    db.query(models.Organization)
                    .filter(models.Organization.id == current_user.organization_id)
                    .first()
                )

            organization_name = organization.name if organization else "Your Organization"
            organization_website = organization.website if organization else None
            inviter_name = (
                current_user.name
                or f"{current_user.given_name or ''} {current_user.family_name or ''}".strip()
                or "Team Member"
            )

            # The "Get started" button. For an existing org-less account it
            # carries the invitation accept link (set above); the recipient
            # joins the org by opening it. For a brand-new account there is
            # nothing to accept, so it mints a magic link that logs them in
            # directly. 7-day TTL — invitation emails are often opened hours or
            # days after they arrive. Failures fall through to the generic
            # sign-in copy.
            magic_link_url = invitation_action_url
            if magic_link_url is None and not _org_sso_enabled(organization):
                try:
                    from rhesis.backend.app.auth.token_utils import create_magic_link_token
                    from rhesis.backend.app.config.settings import get_frontend_settings

                    token = create_magic_link_token(
                        user_id=str(created_user.id),
                        email=created_user.email,
                        expire_minutes=60 * 24 * 7,
                    )
                    fe_url = get_frontend_settings().url
                    magic_link_url = f"{fe_url.rstrip('/')}/auth/magic-link?token={token}"
                except Exception:
                    logger.warning(
                        "Could not mint invitation magic link for %s", created_user.email
                    )

            # Send the invitation email
            success = email_service.send_team_invitation_email(
                recipient_email=created_user.email,
                recipient_name=created_user.name or created_user.given_name,
                organization_name=organization_name,
                organization_website=organization_website,
                inviter_name=inviter_name,
                inviter_email=current_user.email,
                organization_slug=organization.slug if organization else None,
                sso_enabled=_org_sso_enabled(organization),
                magic_link_url=magic_link_url,
                organization=load_organization_brand(db, current_user.organization_id),
            )

            if success:
                logger.info(f"Successfully sent invitation email to {created_user.email}")
            else:
                logger.warning(f"Failed to send invitation email to {created_user.email}")

        except Exception as e:
            logger.error(f"Error sending invitation email to {created_user.email}: {str(e)}")
            # Don't fail user creation if email sending fails

    notify_stock_crossing(db, _quota_gate, QuotaResource.SEATS)

    return onboarding_service.present_user(created_user, current_user.id)


@router.get("/", response_model=list[schemas.User])
@with_count_header(model=models.User)
def read_users(
    response: Response,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get all users with their related objects"""
    organization_id, user_id = tenant_context
    users = user_crud.get_users(
        db=db,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        organization_id=organization_id,
        user_id=user_id,
    )
    return [onboarding_service.present_user(u, current_user.id) for u in users]


@router.get("/settings", response_model=UserSettingsRead)
def get_user_settings(
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Get current user's settings and verification status.

    Returns the user's preferences including model defaults, UI settings,
    notifications, localization, editor, and privacy preferences,
    along with the is_verified flag.
    """
    # Query from database to ensure fresh data
    db_user = db.query(models.User).filter(models.User.id == current_user.id).first()
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")

    return _user_settings_read_payload(db_user, request, current_user, db)


@router.get("/onboarding-status", response_model=OnboardingStatus)
def get_onboarding_status(
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
):
    """Onboarding checklist steps computed from real data, ignoring the seeded example."""
    organization_id, user_id = tenant_context
    return onboarding_service.get_onboarding_status(db, organization_id, user_id)


@router.patch("/settings", response_model=UserSettingsOutput)
@handle_database_exceptions(entity_name="user settings")
def update_user_settings(
    settings_update: UserSettingsUpdate,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Update user settings with partial data (deep merge).

    Only send the fields you want to change. The update will be deep merged
    into existing settings, so you can update nested properties without
    replacing the entire settings object.

    Example request body to update generation model:
    {
        "models": {
            "generation": {
                "model_id": "550e8400-e29b-41d4-a716-446655440000",
                "temperature": 0.7
            }
        }
    }

    Example request body to update UI theme:
    {
        "ui": {
            "theme": "dark"
        }
    }

    Embedding default: including ``models.embedding`` in the body is rejected (422).
    This is temporary.
    """
    _require_person_or_capability(request, current_user, db)

    # Get the user from database
    db_user = db.query(models.User).filter(models.User.id == current_user.id).first()
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")

    # Convert Pydantic model to dict, excluding unset fields but keeping explicit nulls,
    # with UUIDs as strings
    # exclude_unset=True: Only include fields that were explicitly provided in the request
    # exclude_none=False (default): Keep fields that were explicitly set to null
    # (for clearing values)
    settings_dict = settings_update.model_dump(exclude_unset=True, mode="json")

    if _settings_patch_forbids_embedding_update(settings_dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The default embedding model cannot be changed via user settings.",
        )

    _refuse_unfit_model_defaults(db, settings_dict, str(db_user.organization_id))

    # Get the settings manager instance (property creates new instance each time!)
    settings_manager = db_user.settings

    # Update settings using the centralized manager (deep merge)
    settings_manager.update(settings_dict)

    # Persist changes back to the database column using the SAME manager instance
    db_user.user_settings = settings_manager.raw

    # Flag the JSONB column as modified so SQLAlchemy tracks the change
    flag_modified(db_user, "user_settings")

    # Transaction commit is handled automatically by get_tenant_db_session context manager

    logger.info(f"Updated settings for user {db_user.email}")

    return db_user.user_settings


@router.get("/{user_id}", response_model=schemas.User)
def read_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    organization_id, user_id_tenant = tenant_context
    db_user = user_crud.get_user(
        db, user_id=user_id, organization_id=organization_id, tenant_user_id=user_id_tenant
    )
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return onboarding_service.present_user(db_user, current_user.id)


@router.delete("/{user_id}", response_model=schemas.User)
def delete_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    organization_id, user_id_tenant = tenant_context

    try:
        db_user = user_crud.delete_user(
            db, target_user_id=user_id, organization_id=organization_id, user_id=user_id_tenant
        )
        if db_user is None:
            raise HTTPException(status_code=404, detail="User not found")

        return onboarding_service.present_user(db_user, current_user.id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch("/leave-organization", response_model=schemas.User)
def leave_organization(
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Allow a user to leave their current organization.

    This sets the user's organization_id to NULL, removing them from their organization.
    The user account remains active but loses organization access.
    On next login, the user will go through the onboarding flow again.
    The owner can only leave once nobody else is in the organization.

    The user is identified by their authentication token.
    """
    _require_person_or_capability(request, current_user, db)

    # Check if user is part of an organization
    if current_user.organization_id is None:
        raise HTTPException(
            status_code=400, detail="You are not currently part of any organization"
        )

    # Get the user from the database
    db_user = db.query(models.User).filter(models.User.id == current_user.id).first()
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")

    # Store organization name for logging
    organization = None
    if db_user.organization_id:
        organization = (
            db.query(models.Organization)
            .filter(models.Organization.id == db_user.organization_id)
            .first()
        )

    # Ownership can't be handed over, so the others would be left without an owner.
    if (
        organization is not None
        and organization.owner_id == db_user.id
        and user_crud.other_org_member_exists(db, organization.id, db_user.id)
    ):
        raise HTTPException(
            status_code=400,
            detail="You own this organization, so you can't leave while it has other members",
        )

    user_crud.detach_from_organization(db, db_user)
    db.commit()
    db.refresh(db_user)

    # Log the action
    org_name = organization.name if organization else "Unknown"
    logger.info(f"User {db_user.email} left organization {org_name}")

    return db_user


#: How long after creating an org its creator may attach to it here (onboarding).
ORG_ATTACH_WINDOW = timedelta(hours=1)


def _attach_window_open(organization: Organization) -> bool:
    # Where quotas apply, each org has its own allowance; rejoining older owned orgs
    # would let one person cycle through them.
    if not get_application_settings().usage_quotas_enabled:
        return True
    created_at = organization.created_at
    return created_at is not None and datetime.now(timezone.utc) - created_at <= ORG_ATTACH_WINDOW


@router.put("/{user_id}", response_model=schemas.User)
@handle_database_exceptions(
    entity_name="user", custom_unique_message="User with this email already exists"
)
def update_user(
    user_id: uuid.UUID,
    user: schemas.UserUpdate,
    request: Request,
    db: Session = Depends(get_db_session),
    current_user: User = Depends(require_current_user_or_token_without_context),
):
    # Get optional tenant context - may be None during onboarding
    organization_id = str(current_user.organization_id) if current_user.organization_id else None
    user_id_tenant = str(current_user.id) if current_user.id else None

    # Get user with organization filtering (SECURITY CRITICAL)
    # During onboarding, organization_id may be None, which is acceptable
    db_user = user_crud.get_user(
        db, user_id=user_id, organization_id=organization_id, tenant_user_id=user_id_tenant
    )
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found or not accessible")

    # Only allow users to update their own profile, or an org owner (member:manage) to update
    # any profile within their org.  is_superuser is no longer an authorization primitive.
    if str(db_user.id) != str(current_user.id):
        principal = resolve_principal_from_request(current_user, request)
        if not authorize(principal, Permission.Member.MANAGE, project_id=None, db=db):
            raise denial(
                Permission.Member.MANAGE,
                request,
                current_user,
                "Not authorized to update this user",
            )

    had_no_organization = db_user.organization_id is None

    # SECURITY: this endpoint accepts a client-supplied organization_id (needed
    # so a fresh onboarding user can attach the org they just created). Without
    # this check, any orgless user could self-assign an arbitrary organization_id
    # here, and — since a self-update returns a freshly minted session token —
    # get immediate ambient tenant-scope access to that organization's data. The
    # only legitimate case is the org creator attaching to the org they own;
    # everything else (joining someone else's org, reassigning an existing org,
    # doing this on another user's behalf) is rejected. Leaving an org has its
    # own dedicated endpoint and goes through user_crud.update_user unaffected since
    # it sets organization_id to None, not a new value.
    requested_org_id = getattr(user, "organization_id", None)
    if requested_org_id is not None and str(requested_org_id) != str(db_user.organization_id):
        if str(db_user.id) != str(current_user.id) or not had_no_organization:
            raise HTTPException(
                status_code=403, detail="Cannot assign an organization via this endpoint"
            )
        organization = (
            db.query(models.Organization).filter(models.Organization.id == requested_org_id).first()
        )
        if organization is None or str(organization.owner_id) != str(db_user.id):
            raise HTTPException(
                status_code=403, detail="You may only join an organization you created"
            )
        if not _attach_window_open(organization):
            raise HTTPException(
                status_code=403,
                detail="An organization can only be joined this way right after it is "
                "created. Ask one of its members to invite you.",
            )

    # Update the user
    updated_user = user_crud.update_user(db, user_id=user_id, user=user)

    # Joining an org for the first time (e.g. the creator attaching to their own
    # org during onboarding) — seed the default RBAC role now, not later. Every
    # subsequent onboarding call (invite teammates, load-initial-data, the
    # frontend's org-context fetch) is capability-gated on this role existing;
    # deferring assignment locks the creator out of their own onboarding flow
    # once RBAC is enabled. This route runs on a plain (non-tenant) session, so
    # session variables must be set explicitly — organization_member RLS
    # requires app.current_organization for the INSERT to succeed.
    if had_no_organization and updated_user.organization_id is not None:
        from rhesis.backend.app.auth.org_membership_hook import on_user_org_assigned
        from rhesis.backend.app.auth.user_utils import mark_user_joined_if_needed
        from rhesis.backend.app.database import set_session_variables

        set_session_variables(db, str(updated_user.organization_id), str(updated_user.id))
        on_user_org_assigned(db, updated_user.id, updated_user.organization_id)
        mark_user_joined_if_needed(updated_user)

    # A person signed in to the app gets a refreshed session token. Never a key or an
    # app's token: the new JWT would carry none of its scopes or project binding.
    if str(updated_user.id) == str(current_user.id) and is_interactive_request(request):
        new_session_token = create_session_token(updated_user)
        return JSONResponse(
            content={
                "user": schemas.User.model_validate(updated_user).model_dump(mode="json"),
                "session_token": new_session_token,
            }
        )

    return onboarding_service.present_user(updated_user, current_user.id)


@router.post(
    "/request-polyphemus-access",
    response_model=PolyphemusAccessResponse,
    **capability(Permission.Polyphemus.REQUEST),
)
def request_polyphemus_access(
    request_data: PolyphemusAccessRequest,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Request access to the Polyphemus adversarial model.

    Records the access request in user settings and sends an email
    notification to admins for review.
    """
    try:
        success, message = polyphemus_service.request_access(
            db=db,
            user=current_user,
            justification=request_data.justification,
            expected_monthly_requests=request_data.expected_monthly_requests,
        )
        return PolyphemusAccessResponse(success=success, message=message)
    except ValueError as e:
        raise HTTPException(status_code=403, detail=str(e))
