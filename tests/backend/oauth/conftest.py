"""Fixtures for the browser sign-in tests."""

import uuid

import pytest

from rhesis.backend.app.config.settings import get_auth_settings
from tests.backend.fixtures.fake_redis import fake_redis_manager
from tests.backend.fixtures.test_setup import create_test_organization_and_user

ISSUER = "http://testserver"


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
