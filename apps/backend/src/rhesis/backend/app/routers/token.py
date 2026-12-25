import uuid
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, List

if TYPE_CHECKING:
    from rhesis.backend.app.auth.principal import Principal

from fastapi import Body, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.principal import AuthKind, resolve_principal_from_request
from rhesis.backend.app.auth.token_utils import generate_api_token
from rhesis.backend.app.auth.user_utils import (
    refuse_signed_in_apps,
    require_current_user_or_token,
    revoking_grant,
)

# Imported as a module, not by name: the route handlers below are called
# create_token, update_token, delete_token, ... too, and a bare function
# import would shadow them.
from rhesis.backend.app.crud import token as token_crud
from rhesis.backend.app.crud.oauth_grant import grant_issued_for
from rhesis.backend.app.dependencies import (
    get_project_context,
    get_tenant_context,
    get_tenant_db_session,
)
from rhesis.backend.app.models.user import User
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.token import (
    TokenBulkDeleteRequest,
    TokenBulkDeleteResponse,
    TokenCreate,
    TokenCreateResponse,
    TokenEdit,
    TokenInfoResponse,
    TokenRead,
    TokenUpdate,
)
from rhesis.backend.app.utils.database_exceptions import handle_database_exceptions
from rhesis.backend.app.utils.encryption import hash_token

router = RhesisRouter(
    prefix="/tokens",
    tags=["tokens"],
    responses={404: {"description": "Not found"}},
    resource="token",
)


@router.post("/", response_model=TokenCreateResponse, dependencies=[Depends(refuse_signed_in_apps)])
@handle_database_exceptions(
    entity_name="token", custom_unique_message="Token with this name already exists"
)
def create_token(
    request: Request,
    data: dict = Body(...),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    project_id: str | None = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Create a new API token.

    Optional ``scopes`` field accepts a list of capability strings
    (e.g. ``["testset:read", "endpoint:read"]``).  When supplied, every
    scope must be within the caller's own effective permissions
    (scopes ⊆ issuer — SP9).  Every authorization decision is then
    intersected with them, with or without EE RBAC.
    """
    name = data.get("name")
    expires_in_days = data.get("expires_in_days")

    if not name:
        raise HTTPException(status_code=400, detail="Name is required")

    # A key without a project sees only org-level rows, so it can do strictly less than a
    # project one, which reads its project's rows and the org's. Nothing asks for that, and
    # the connector refuses such a key, so don't mint one by omission.
    if project_id is None:
        raise HTTPException(
            status_code=400,
            detail="A token belongs to a project. Choose one first, or send it in X-Project-Id.",
        )

    principal = resolve_principal_from_request(current_user, request)
    requested_scopes = _requested_scopes(data, principal)

    # SP9: scopes ⊆ issuer check — a token may not exceed the creator's
    # own effective permissions.  We check unconditionally so a downgraded
    # user cannot back-door-escalate via a stale wide-scope token.
    if requested_scopes is not None:
        if not isinstance(requested_scopes, list) or not all(
            isinstance(s, str) for s in requested_scopes
        ):
            raise HTTPException(status_code=422, detail="scopes must be a list of strings")
        _validate_token_scopes(requested_scopes, principal, db)

    organization_id, user_id = tenant_context
    token_value = generate_api_token()
    token_data = {
        "name": name,
        "token": token_value,
        "token_hash": hash_token(token_value),
        "token_type": "bearer",
        "token_obfuscated": token_value[:3] + "..." + token_value[-4:],
        "expires_at": (
            datetime.now(timezone.utc) + timedelta(days=expires_in_days)
            if expires_in_days is not None
            else None
        ),
        "user_id": user_id,
        "organization_id": organization_id,
        "scopes": requested_scopes,
        "project_id": project_id,
        # A key minted with an app-enrolled key dies with that app's sign-in too.
        "issued_for": grant_issued_for(grant) if (grant := revoking_grant(request)) else None,
    }

    token_create = TokenCreate(**token_data)
    created_token = token_crud.create_token(
        db=db, token=token_create, organization_id=organization_id, user_id=user_id
    )

    return TokenCreateResponse(
        id=created_token.id,
        access_token=created_token.token,
        token_obfuscated=created_token.token_obfuscated,
        token_type=created_token.token_type,
        expires_at=created_token.expires_at,
        name=created_token.name,
        project_id=created_token.project_id,
    )


def _requested_scopes(data: dict, principal: "Principal") -> list | None:
    """The scopes for the new token; omitted means the caller's own.

    For a session that is ``None`` (the owner's full access). A scoped token
    passes its scopes on, so leaving ``scopes`` out can't mint a wider child.
    """
    if "scopes" in data and data["scopes"] is not None:
        return data["scopes"]
    if principal.kind == AuthKind.TOKEN and principal.scopes is not None:
        return sorted(principal.scopes)
    return None


def _check_refresh_allowed(token, principal: "Principal", db: Session) -> None:
    """A scoped or project-bound token may only refresh tokens no wider than itself.

    Refreshing returns the new token value, so it is the same as minting it.
    """
    if principal.kind != AuthKind.TOKEN:
        return
    if principal.token_project_id is not None and token.project_id != principal.token_project_id:
        raise HTTPException(status_code=403, detail="Token belongs to a different project")
    if principal.scopes is None:
        return
    if token.scopes is None:
        raise HTTPException(
            status_code=403, detail="A scoped token cannot refresh an unscoped token"
        )
    _validate_token_scopes(list(token.scopes), principal, db)


def _validate_token_scopes(scopes: list[str], principal: "Principal", db: Session) -> None:
    """Raise 422 when any requested scope exceeds the caller's own permissions.

    SP9 invariant: scopes ⊆ issuer permissions.  The caller cannot create a
    token that grants more access than they currently hold.  This also prevents
    a downgraded user from re-materialising permissions they no longer have.

    Chained-mint guard: when the request itself is authenticated via a scoped
    token, the requested scopes must also be within that token's own scopes —
    preventing privilege escalation by minting a wider child token.

    In the community tier every valid capability string is permitted (RBAC is
    an EE-only feature, so scopes have nothing granular to enforce against).
    Where RBAC is active we call the provider's ``get_effective_permissions``
    so the check matches exactly what ``authorize()`` would decide.
    """
    from rhesis.backend.app.auth.capabilities import get_all_capabilities
    from rhesis.backend.app.auth.rbac import get_authorization_provider, rbac_active_for

    # SP9 chained-mint guard: a scoped token cannot mint a token with wider scopes.
    if principal.kind == AuthKind.TOKEN and principal.scopes is not None:
        out_of_token_scope = set(scopes) - principal.scopes
        if out_of_token_scope:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Requested scopes exceed authenticating token's scopes: "
                    f"{sorted(out_of_token_scope)}"
                ),
            )

    # Validate that all requested scopes are known capability strings.
    # Skip when the capability cache is not yet populated (early startup / tests).
    all_caps = set(get_all_capabilities())
    if all_caps:
        unknown = set(scopes) - all_caps
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown capability strings in scopes: {sorted(unknown)}",
            )

    if not rbac_active_for(principal.organization_id, db):
        # No roles to bound the scopes by: any known capability may be requested,
        # and authorization still intersects with what the token carries.
        return

    # RBAC active — validate scopes ⊆ caller's effective permissions.
    provider = get_authorization_provider()
    # project_id=None intentionally validates against the caller's org-level
    # role (the org-role ceiling) rather than a specific project role.  This is
    # the conservative correct baseline: if a project-membership role grants
    # fewer permissions than the org role, the caller cannot create a token with
    # those extra org-level caps and then use it in that project — the EE
    # provider will intersect at authorization time anyway.  The inverse
    # (project role wider than org role) is not currently supported.
    effective = provider.get_effective_permissions(principal, project_id=None, db=db)
    if not effective:
        # RBAC not active for this org or no role assigned (community fallback
        # path) — skip the ⊆ check; the caller can hold any valid capability.
        return
    out_of_bounds = set(scopes) - effective
    if out_of_bounds:
        raise HTTPException(
            status_code=422,
            detail=(f"Requested scopes exceed your effective permissions: {sorted(out_of_bounds)}"),
        )


@router.get("/current", response_model=TokenInfoResponse)
def current_token_info(
    request: Request,
    current_user: User = Depends(require_current_user_or_token),
):
    """Return project_id and organization_id for the calling API token."""
    token_project_id = getattr(request.state, "api_token_project_id", None)
    organization_id = str(current_user.organization_id) if current_user.organization_id else None

    return TokenInfoResponse(
        project_id=token_project_id,
        organization_id=organization_id,
        user_email=current_user.email,
    )


@router.get("/", response_model=List[TokenRead])
def read_tokens(
    response: Response,
    skip: int = 0,
    limit: int = 100,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    project_id: str | None = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """List active API tokens for the current user, scoped to the active project."""
    organization_id, user_id = tenant_context

    count = token_crud.count_user_tokens(
        db=db,
        user_id=current_user.id,
        filter=filter,
        organization_id=organization_id,
        project_id=project_id,
    )
    response.headers["X-Total-Count"] = str(count)

    return token_crud.get_user_tokens(
        db=db,
        user_id=current_user.id,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        organization_id=organization_id,
        project_id=project_id,
    )


@router.get("/{token_id}", response_model=TokenRead)
def read_token(
    token_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get a token by ID."""
    organization_id, user_id = tenant_context
    db_token = token_crud.get_token(
        db, token_id=token_id, organization_id=organization_id, user_id=user_id
    )
    if db_token is None:
        raise HTTPException(status_code=404, detail="Token not found")
    return db_token


@router.delete("/bulk", response_model=TokenBulkDeleteResponse)
def bulk_delete_tokens(
    request: TokenBulkDeleteRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete (revoke) multiple tokens at once.

    Registered before /{token_id} below -- FastAPI matches routes in
    registration order, so a literal /bulk path must come first or a
    /{token_id}-shaped route would swallow it (treating "bulk" as an id).
    """
    organization_id, user_id = tenant_context
    return token_crud.bulk_revoke_tokens(
        db=db,
        token_ids=request.token_ids,
        organization_id=organization_id,
        user_id=user_id,
    )


@router.delete("/{token_id}", response_model=TokenRead)
def delete_token(
    token_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete (revoke) a token by ID."""
    organization_id, user_id = tenant_context
    db_token = token_crud.revoke_token(
        db, token_id=token_id, organization_id=organization_id, user_id=user_id
    )
    if db_token is None:
        raise HTTPException(status_code=404, detail="Token not found")
    return db_token


@router.put("/{token_id}", response_model=TokenRead)
def update_token(
    token_id: uuid.UUID,
    token: TokenEdit,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Update a token by ID.

    Token ``scopes`` are immutable after creation: the SP9 ``scopes ⊆ issuer``
    and chained-mint guards run only at mint time, so changing scopes requires
    creating a new token rather than editing an existing one.
    """
    if "scopes" in token.model_fields_set:
        raise HTTPException(
            status_code=422,
            detail="Token scopes are immutable; create a new token to change them",
        )

    organization_id, user_id = tenant_context
    edit = TokenUpdate(**token.model_dump(include={"name", "expires_at"}, exclude_unset=True))
    db_token = token_crud.update_token(
        db, token_id=token_id, token=edit, organization_id=organization_id, user_id=user_id
    )
    if db_token is None:
        raise HTTPException(status_code=404, detail="Token not found")
    return db_token


@router.post(
    "/{token_id}/refresh",
    response_model=TokenCreateResponse,
    dependencies=[Depends(refuse_signed_in_apps)],
)
def refresh_token(
    request: Request,
    token_id: uuid.UUID,
    data: dict = Body(...),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Refresh token with new value and expiration"""
    organization_id, user_id = tenant_context

    token = token_crud.get_token(
        db=db, token_id=token_id, organization_id=organization_id, user_id=user_id
    )
    if not token:
        raise HTTPException(status_code=404, detail="Token not found")
    _check_refresh_allowed(token, resolve_principal_from_request(current_user, request), db)

    new_token_value = generate_api_token()
    expires_in_days = data.get("expires_in_days")

    expires_at = None
    if expires_in_days is not None:
        expires_at = datetime.now(timezone.utc) + timedelta(days=int(expires_in_days))

    token_update = TokenUpdate(
        token=new_token_value,
        token_hash=hash_token(new_token_value),
        token_obfuscated=new_token_value[:3] + "..." + new_token_value[-4:],
        last_refreshed_at=datetime.now(timezone.utc),
        expires_at=expires_at,
    )

    updated_token = token_crud.update_token(
        db=db,
        token_id=token_id,
        token=token_update,
        organization_id=organization_id,
        user_id=user_id,
    )
    if updated_token is None:
        raise HTTPException(status_code=404, detail="Token not found")

    # Return the special response that includes the actual token value
    return TokenCreateResponse(
        id=updated_token.id,
        access_token=updated_token.token,
        token_obfuscated=updated_token.token_obfuscated,
        token_type=updated_token.token_type,
        expires_at=updated_token.expires_at,
        name=updated_token.name,
        last_refreshed_at=updated_token.last_refreshed_at,
    )
