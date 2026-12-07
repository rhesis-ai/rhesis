"""CRUD operations for API tokens.

Token rows are exempt from the ambient scope auto-filter, so organization scoping here is
explicit: ``get_user_tokens``, ``count_user_tokens``, ``revoke_user_tokens`` and
``get_token_by_value`` all take ``organization_id`` and apply the filter by hand. Passing
``None`` means no organization filter at all -- callers that serve a request must pass it.

``get_token_by_value`` sits on the auth hot path (``auth/token_validation.py`` runs it for
every API-token request). It looks tokens up by their SHA-256 ``token_hash`` column, which
is indexed and deterministic, instead of decrypting every row; the decrypted value is then
compared as a guard against hash collisions.
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.utils.crud_utils import (
    bulk_delete,
    bulk_delete_by_ids,
    bulk_update,
    create_item,
    delete_item,
    get_item,
    get_items,
    update_item,
)
from rhesis.backend.app.utils.query_utils import QueryBuilder

logger = logging.getLogger(__name__)


def get_token(
    db: Session, token_id: uuid.UUID, organization_id: str | None = None, user_id: str | None = None
) -> Optional[models.Token]:
    """The caller's own token, or None. Tokens are personal: same-org members get None."""
    token = get_item(db, models.Token, token_id, organization_id, user_id)
    if token is None or str(token.user_id) != str(user_id):
        return None
    return token


def get_tokens(
    db: Session,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
) -> List[models.Token]:
    return get_items(db, models.Token, skip, limit, sort_by, sort_order, filter)


def get_user_tokens(
    db: Session,
    user_id: uuid.UUID,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
    valid_only: bool = False,
    organization_id: str | None = None,
    project_id: str | None = None,
) -> List[models.Token]:
    """Get all active bearer tokens for a user with pagination and sorting

    Args:
        db: Database session
        user_id: User ID to get tokens for
        skip: Number of records to skip
        limit: Maximum number of records to return
        sort_by: Field to sort by
        sort_order: Sort order (asc/desc)
        filter: OData filter string
        valid_only: If True, only returns valid (non-expired) tokens
        organization_id: Organization ID for filtering
        project_id: Project ID for filtering (Token is exempt from auto-filter)

    Returns:
        List of token objects
    """
    query_builder = (
        QueryBuilder(db, models.Token)
        .with_organization_filter(organization_id)
        .with_custom_filter(
            lambda q: q.filter(models.Token.user_id == user_id, models.Token.token_type == "bearer")
        )
    )

    if project_id is not None:
        query_builder = query_builder.with_custom_filter(
            lambda q: q.filter(models.Token.project_id == project_id)
        )

    # Add validity check if requested
    if valid_only:
        now = datetime.now(timezone.utc)
        query_builder = query_builder.with_custom_filter(
            lambda q: q.filter(
                # Token is either never-expiring (expires_at is None) or not yet expired
                (models.Token.expires_at.is_(None)) | (models.Token.expires_at > now)
            )
        )

    return (
        query_builder.with_odata_filter(filter)
        .with_pagination(skip, limit)
        .with_sorting(sort_by, sort_order)
        .all()
    )


def count_user_tokens(
    db: Session,
    user_id: uuid.UUID,
    filter: str | None = None,
    organization_id: str | None = None,
    project_id: str | None = None,
) -> int:
    """Count all active bearer tokens for a user

    This function applies the same filters as get_user_tokens to ensure
    the count matches the actual number of tokens the user can see.

    Args:
        db: Database session
        user_id: User ID to count tokens for
        filter: OData filter string
        organization_id: Organization ID for filtering
        project_id: Project ID for filtering (Token is exempt from auto-filter)

    Returns:
        Count of token objects
    """
    query_builder = (
        QueryBuilder(db, models.Token)
        .with_organization_filter(organization_id)
        .with_custom_filter(
            lambda q: q.filter(models.Token.user_id == user_id, models.Token.token_type == "bearer")
        )
    )

    if project_id is not None:
        query_builder = query_builder.with_custom_filter(
            lambda q: q.filter(models.Token.project_id == project_id)
        )

    return query_builder.with_odata_filter(filter).count()


def create_token(
    db: Session,
    token: schemas.TokenCreate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> models.Token:
    """Create token."""
    return create_item(db, models.Token, token, organization_id, user_id)


def mint_api_token(
    db: Session,
    user: models.User,
    name: str,
    *,
    project_id: uuid.UUID | None = None,
    scopes: List[str] | None = None,
    issued_for: str | None = None,
    expires_at: datetime | None = None,
) -> str:
    """Create an ``rh-`` token for *user* and return its value, the only time it is seen.

    For keys handed to software rather than typed by a person: an enrolled agent, a
    local instance's cloud link. ``issued_for`` lets ``revoke_issued_tokens`` find them.
    """
    from rhesis.backend.app.auth.token_utils import generate_api_token
    from rhesis.backend.app.utils.encryption import hash_token

    value = generate_api_token()
    create_token(
        db,
        schemas.TokenCreate(
            name=name[:255],
            token=value,
            token_hash=hash_token(value),
            token_obfuscated=f"{value[:3]}...{value[-4:]}",
            user_id=user.id,
            organization_id=user.organization_id,
            project_id=project_id,
            scopes=scopes,
            issued_for=issued_for,
            expires_at=expires_at,
        ),
        organization_id=str(user.organization_id),
        user_id=str(user.id),
    )
    return value


def revoke_issued_tokens(db: Session, issued_for: str, user_id: uuid.UUID | None = None) -> int:
    """Soft delete every live key minted for *issued_for* (of one user, when given)."""
    criteria = [models.Token.issued_for == issued_for, models.Token.deleted_at.is_(None)]
    if user_id is not None:
        criteria.append(models.Token.user_id == user_id)
    ids = bulk_update(
        db,
        models.Token,
        criteria,
        {models.Token.deleted_at: datetime.now(timezone.utc)},
        synchronize_session=False,
    )
    return len(ids)


def update_token(
    db: Session,
    token_id: uuid.UUID,
    token: schemas.TokenUpdate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.Token]:
    """Update the caller's own token."""
    if get_token(db, token_id, organization_id, user_id) is None:
        return None
    return update_item(db, models.Token, token_id, token, organization_id, user_id)


def revoke_token(
    db: Session, token_id: uuid.UUID, organization_id: str | None = None, user_id: str | None = None
) -> Optional[models.Token]:
    """Revoke the caller's own token."""
    if get_token(db, token_id, organization_id, user_id) is None:
        return None
    return delete_item(db, models.Token, token_id, organization_id, user_id)


def bulk_revoke_tokens(
    db: Session,
    token_ids: List[uuid.UUID],
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Dict[str, List[str]]:
    """Soft delete (revoke) several of the caller's own tokens in one transaction.

    Other members' tokens are reported as not found, like ids that do not exist.
    """
    result = bulk_delete_by_ids(
        db,
        models.Token,
        token_ids,
        organization_id=organization_id,
        user_id=user_id,
        owner_attr="user_id",
    )
    result["not_found_ids"] += result.pop("forbidden_ids")
    return result


def revoke_user_tokens(db: Session, user_id: uuid.UUID, organization_id: str | None = None) -> int:
    """Revoke all tokens for a user with organization filtering (SECURITY CRITICAL)"""
    criteria = [models.Token.user_id == user_id]

    # Apply organization filtering (SECURITY CRITICAL)
    if organization_id:
        criteria.append(models.Token.organization_id == uuid.UUID(organization_id))

    # Transaction commit is handled by the session context manager
    return len(bulk_delete(db, models.Token, criteria))


def mark_token_used(db: Session, token: models.Token, when: datetime) -> None:
    """Stamp ``last_used_at``. ``add`` attaches a token loaded by another session."""
    token.last_used_at = when
    db.add(token)


def get_token_by_value(db: Session, token_value: str, organization_id: str | None = None):
    """Retrieve a token by its value with organization filtering (SECURITY CRITICAL)

    Uses SHA-256 hash for efficient O(1) indexed lookup instead of decrypting all tokens.
    The token hash is deterministic, allowing direct SQL queries, while the token itself
    remains encrypted for security.
    """
    from rhesis.backend.app.utils.encryption import hash_token

    # Compute hash of incoming token for lookup
    token_hash_value = hash_token(token_value)

    # Build query using hash index
    query = db.query(models.Token).filter(models.Token.token_hash == token_hash_value)

    # Apply organization filtering (SECURITY CRITICAL)
    if organization_id:
        from uuid import UUID

        query = query.filter(models.Token.organization_id == UUID(organization_id))

    # Get token by hash (O(1) with index)
    token = query.first()

    # Optional: Verify the decrypted token matches (defense in depth)
    # This protects against the unlikely case of hash collisions
    if token and token.token != token_value:
        # Hash collision detected - this should be extremely rare

        logger.warning(f"Token hash collision detected for token_id={token.id}")
        return None

    return token
