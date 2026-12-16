"""PUT /users/{own id} hands out a fresh session token only to a person signed in to the app.

A key or an app's token asking for one would otherwise trade its scopes and project
binding for an unrestricted session.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from rhesis.backend.app.auth import client_token_hook
from rhesis.backend.app.auth.token_utils import RHESIS_TOKEN_AUDIENCE, create_session_token
from tests.backend.fixtures.test_setup import create_test_organization_and_user


@pytest.fixture
def member(test_db):
    suffix = uuid.uuid4().hex[:8]
    _, user, key = create_test_organization_and_user(
        test_db, f"Self Org {suffix}", f"self_{suffix}@rhesis-test.com", "Self User"
    )
    test_db.commit()
    return user, key


def _update_self(client, user, token):
    return client.put(f"/users/{user.id}", json={}, headers={"Authorization": f"Bearer {token}"})


def test_a_signed_in_person_gets_a_fresh_session_token(client, member):
    user, _ = member
    response = _update_self(client, user, create_session_token(user))
    assert response.status_code == 200, response.text
    assert response.json()["session_token"]


def test_an_api_key_gets_no_session_token(client, member):
    user, key = member
    response = _update_self(client, user, key.token)
    assert response.status_code == 200, response.text
    assert "session_token" not in response.json()


def test_an_app_token_gets_no_session_token(client, member, monkeypatch):
    monkeypatch.setattr(client_token_hook, "_check", lambda *_: True)
    user, _ = member
    app_token = create_session_token(
        user,
        azp="https://agent.example/client.json",
        aud=RHESIS_TOKEN_AUDIENCE,
        scope="read",
        epoch=datetime.now(timezone.utc) - timedelta(seconds=5),
    )
    response = _update_self(client, user, app_token)
    assert response.status_code == 200, response.text
    assert "session_token" not in response.json()
