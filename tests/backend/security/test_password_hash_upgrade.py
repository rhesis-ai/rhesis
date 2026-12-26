"""Logging in replaces a bcrypt password hash with Argon2id, once, and never blocks the login."""

import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from passlib.hash import bcrypt
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.auth.constants import AuthProviderType
from rhesis.backend.app.auth.providers import email as email_provider
from rhesis.backend.app.crud import user as user_crud
from rhesis.backend.app.schemas import UserCreate
from rhesis.backend.app.utils.encryption import hash_password, verify_password

PASSWORD = "Correct-Horse-Battery-9"


def _bcrypt_user(test_db: Session, org_id: str | None, password: str = PASSWORD) -> models.User:
    user = user_crud.create_user(
        test_db,
        UserCreate(
            email=f"upgrade-{uuid.uuid4().hex[:10]}@example.com",
            password_hash=bcrypt.using(rounds=4).hash(password),
            provider_type=AuthProviderType.EMAIL,
            is_active=True,
            is_email_verified=True,
            organization_id=uuid.UUID(org_id) if org_id else None,
        ),
    )
    test_db.flush()
    return user


@pytest.fixture
def bcrypt_user(test_db: Session, test_org_id: str) -> models.User:
    return _bcrypt_user(test_db, test_org_id)


def _login(client: TestClient, user: models.User, password: str = PASSWORD) -> int:
    response = client.post("/auth/login/email", json={"email": user.email, "password": password})
    client.cookies.clear()
    return response.status_code


def _stored_hash(db: Session, user: models.User) -> str:
    db.refresh(user)
    return user.password_hash


@pytest.mark.integration
@pytest.mark.security
class TestPasswordHashUpgrade:
    def test_login_upgrades_a_bcrypt_hash_once(
        self, client: TestClient, test_db: Session, bcrypt_user: models.User
    ):
        assert _login(client, bcrypt_user) == status.HTTP_200_OK
        upgraded = _stored_hash(test_db, bcrypt_user)
        assert upgraded.startswith("$argon2id$")

        assert _login(client, bcrypt_user) == status.HTTP_200_OK
        assert _stored_hash(test_db, bcrypt_user) == upgraded

    def test_login_upgrades_a_user_without_an_organization(
        self, client: TestClient, test_db: Session
    ):
        user = _bcrypt_user(test_db, None)
        assert _login(client, user) == status.HTTP_200_OK
        assert _stored_hash(test_db, user).startswith("$argon2id$")

    def test_a_typo_past_72_bytes_is_never_stored(
        self, client: TestClient, test_db: Session, test_org_id: str
    ):
        """bcrypt accepts it, so storing it would lock out the real password."""
        password = "Long-Passphrase-" * 5
        user = _bcrypt_user(test_db, test_org_id, password)
        before = user.password_hash

        for typed in (password[:-1] + "x", password[:72]):
            assert _login(client, user, typed) == status.HTTP_200_OK
            assert _stored_hash(test_db, user) == before
        assert _login(client, user, password) == status.HTTP_200_OK

    def test_wrong_password_leaves_the_hash_alone(
        self, client: TestClient, test_db: Session, bcrypt_user: models.User
    ):
        before = bcrypt_user.password_hash
        assert _login(client, bcrypt_user, "not-the-password") == status.HTTP_401_UNAUTHORIZED
        assert _stored_hash(test_db, bcrypt_user) == before

    def test_login_survives_a_failed_upgrade(
        self, client: TestClient, test_db: Session, bcrypt_user: models.User, monkeypatch, caplog
    ):
        before = bcrypt_user.password_hash
        # Longer than the column, so the UPDATE itself fails in the database.
        monkeypatch.setattr(email_provider, "hash_password", lambda _: "x" * 300)

        assert _login(client, bcrypt_user) == status.HTTP_200_OK
        assert _stored_hash(test_db, bcrypt_user) == before
        assert "Could not upgrade a password hash: DataError" in caplog.text
        assert before not in caplog.text

    def test_upgrade_does_not_undo_a_concurrent_password_reset(
        self, test_db: Session, bcrypt_user: models.User
    ):
        checked_hash = bcrypt_user.password_hash
        bcrypt_user.password_hash = hash_password("Reset-In-The-Meantime-7")
        test_db.flush()

        user_crud.replace_password_hash(
            test_db, bcrypt_user.id, checked_hash, hash_password(PASSWORD)
        )

        assert verify_password("Reset-In-The-Meantime-7", _stored_hash(test_db, bcrypt_user))
