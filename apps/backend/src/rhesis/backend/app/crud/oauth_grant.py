"""CRUD for OAuth grants. Every function takes the user or the grant id; there is no RLS."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from rhesis.backend.app.auth.constants import OAUTH_REFRESH_CLIENT_PREFIX
from rhesis.backend.app.models.oauth_grant import OAuthGrant
from rhesis.backend.app.models.refresh_token import RefreshToken
from rhesis.backend.app.utils.crud_utils import bulk_update


def create_grant(
    db: Session,
    *,
    grant_id: uuid.UUID,
    user_id: uuid.UUID,
    client_id: str,
    client_name: str,
    scope: str,
) -> OAuthGrant:
    grant = OAuthGrant(
        id=grant_id,
        user_id=user_id,
        client_id=client_id,
        client_name=client_name,
        scope=scope,
        token_epoch=datetime.now(timezone.utc),
    )
    db.add(grant)
    db.commit()
    return grant


def get_grant(db: Session, grant_id: uuid.UUID) -> OAuthGrant | None:
    return db.query(OAuthGrant).filter(OAuthGrant.id == grant_id).first()


def list_active_grants(db: Session, user_id: uuid.UUID) -> list[OAuthGrant]:
    return (
        db.query(OAuthGrant)
        .filter(OAuthGrant.user_id == user_id, OAuthGrant.revoked_at.is_(None))
        .order_by(OAuthGrant.created_at.desc())
        .all()
    )


def get_active_user_grant(db: Session, user_id: uuid.UUID, grant_id: uuid.UUID):
    return (
        db.query(OAuthGrant)
        .filter(
            OAuthGrant.id == grant_id,
            OAuthGrant.user_id == user_id,
            OAuthGrant.revoked_at.is_(None),
        )
        .first()
    )


def revoke_grant(db: Session, grant: OAuthGrant) -> None:
    """End a grant: its access tokens fail on their next request, its refresh tokens now."""
    grant.revoke()
    bulk_update(
        db,
        RefreshToken,
        [
            RefreshToken.client_id == f"{OAUTH_REFRESH_CLIENT_PREFIX}{grant.id}",
            RefreshToken.revoked_at.is_(None),
        ],
        {RefreshToken.revoked_at: datetime.now(timezone.utc)},
        synchronize_session=False,
    )
    db.commit()
