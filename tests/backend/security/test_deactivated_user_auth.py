"""A deactivated account (``is_active`` false) can't authenticate with any credential.

Covers the session JWT, the browser cookie session, ``rh-`` API tokens and
WebSocket tokens. An account whose ``is_active`` is NULL, from before the column
had a database default, keeps working.
"""

import base64
import json
import time
import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.auth.constants import AuthProviderType
from rhesis.backend.app.auth.session_utils import SESSION_ISSUED_AT_KEY
from rhesis.backend.app.auth.token_utils import create_session_token
from rhesis.backend.app.auth.url_utils import OAUTH_COOKIE_NAME
from rhesis.backend.app.auth.user_utils import _load_user_by_id, is_deactivated
from rhesis.backend.app.config.settings import get_auth_settings
from rhesis.backend.app.crud import user as user_crud
from rhesis.backend.app.schemas import UserCreate
from tests.backend.fixtures.fake_redis import fake_redis_manager
from tests.backend.fixtures.test_setup import create_test_api_token


def _user(db: Session, org_id: str) -> models.User:
    user = user_crud.create_user(
        db,
        UserCreate(
            email=f"deactivated-{uuid.uuid4().hex[:10]}@example.com",
            provider_type=AuthProviderType.GOOGLE,
            is_active=True,
            is_email_verified=True,
            organization_id=uuid.UUID(org_id),
        ),
    )
    db.flush()
    return user


def _deactivate(db: Session, user: models.User) -> None:
    user.is_active = False
    db.flush()


def _status(client: TestClient, headers: dict) -> int:
    return client.get("/users/settings", headers=headers).status_code


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _cookie(user_id: str) -> str:
    """Sign a Starlette session cookie for ``user_id`` the way the backend does."""
    payload = {"user_id": user_id, SESSION_ISSUED_AT_KEY: int(time.time()) - 600}
    data = base64.b64encode(json.dumps(payload).encode())
    return TimestampSigner(get_auth_settings().session_secret_key).sign(data).decode()


@pytest.mark.security
class TestDeactivatedUserIsRejected:
    def test_session_jwt(self, client: TestClient, test_db: Session, test_org_id: str):
        user = _user(test_db, test_org_id)
        token = create_session_token(user)
        with fake_redis_manager():
            assert _status(client, _bearer(token)) == status.HTTP_200_OK
            _deactivate(test_db, user)
            assert _status(client, _bearer(token)) == status.HTTP_401_UNAUTHORIZED

    def test_api_token(self, client: TestClient, test_db: Session, test_org_id: str):
        user = _user(test_db, test_org_id)
        token = create_test_api_token(test_db, user, name="deactivated").token
        with fake_redis_manager():
            assert _status(client, _bearer(token)) == status.HTTP_200_OK
            _deactivate(test_db, user)
            assert _status(client, _bearer(token)) == status.HTTP_401_UNAUTHORIZED

    def test_cookie_session(self, client: TestClient, test_db: Session, test_org_id: str):
        user = _user(test_db, test_org_id)
        cookie = _cookie(str(user.id))
        with fake_redis_manager():
            client.cookies.set(OAUTH_COOKIE_NAME, cookie)
            try:
                assert client.get("/users/settings").status_code == status.HTTP_200_OK
                _deactivate(test_db, user)
                client.cookies.set(OAUTH_COOKIE_NAME, cookie)
                assert client.get("/users/settings").status_code == status.HTTP_401_UNAUTHORIZED
            finally:
                client.cookies.clear()

    def test_user_lookup_behind_websocket_tokens(self, test_db: Session, test_org_id: str):
        user = _user(test_db, test_org_id)
        assert _load_user_by_id(str(user.id)) is not None
        _deactivate(test_db, user)
        assert _load_user_by_id(str(user.id)) is None


@pytest.mark.security
@pytest.mark.skipif(
    not models.User.__table__.c.is_active.nullable,
    reason="is_active is NOT NULL, so no account can hold NULL",
)
def test_null_is_active_is_not_deactivated(test_db: Session, test_org_id: str):
    """Rows from before ``is_active`` had a database default may hold NULL."""
    user = _user(test_db, test_org_id)
    user.is_active = None
    test_db.flush()
    assert not is_deactivated(user)
    assert _load_user_by_id(str(user.id)) is not None
