"""A client-bound JWT is checked against its API client's current epoch and status."""

import uuid

import pytest

from rhesis.backend.app.auth import client_token_hook
from rhesis.backend.app.auth.token_utils import create_session_token
from rhesis.backend.app.auth.user_utils import get_user_from_jwt
from rhesis.backend.app.models.user import User
from rhesis.backend.ee.api_clients.clients import AuthClient, hash_client_secret
from rhesis.backend.ee.api_clients.router import _rotate_client, _set_client_disabled
from rhesis.backend.ee.api_clients.token_check import client_token_current, forget_client

pytestmark = [pytest.mark.ee, pytest.mark.integration]


@pytest.fixture
def registered_check():
    previous = client_token_hook.get_client_token_check()
    client_token_hook.reset_client_token_check()
    client_token_hook.register_client_token_check(client_token_current)
    yield
    client_token_hook.reset_client_token_check()
    if previous is not None:
        client_token_hook.register_client_token_check(previous)


@pytest.fixture
def client_and_token(test_db, test_org_id, authenticated_user_id, registered_check):
    row = AuthClient(
        organization_id=test_org_id,
        client_id=f"sync-{uuid.uuid4().hex[:8]}",
        client_secret_hash=hash_client_secret("s3cret"),
        expected_subject_azp="sync-azp",
        allowed_scopes=["read"],
        default_scope="read",
    )
    test_db.add(row)
    test_db.flush()
    forget_client(test_org_id, row.client_id)
    user = test_db.get(User, uuid.UUID(authenticated_user_id))
    token = create_session_token(user, azp=row.client_id, epoch=row.token_epoch, scope="read")
    yield row, token
    forget_client(test_org_id, row.client_id)


async def _accepted(token: str) -> bool:
    from rhesis.backend.app.auth.token_utils import get_secret_key

    return await get_user_from_jwt(token, get_secret_key()) is not None


@pytest.mark.asyncio
async def test_token_works_until_the_client_is_rotated(test_db, test_org_id, client_and_token):
    row, token = client_and_token
    assert await _accepted(token)

    _rotate_client(test_db, test_org_id, str(row.id))

    assert not await _accepted(token)


@pytest.mark.asyncio
async def test_token_is_refused_while_the_client_is_disabled(
    test_db, test_org_id, client_and_token
):
    row, token = client_and_token
    assert await _accepted(token)

    _set_client_disabled(test_db, test_org_id, str(row.id), True)
    assert not await _accepted(token)

    _set_client_disabled(test_db, test_org_id, str(row.id), False)
    assert await _accepted(token)


@pytest.mark.asyncio
async def test_token_is_refused_once_the_client_is_deleted(test_db, test_org_id, client_and_token):
    row, token = client_and_token
    assert await _accepted(token)

    # Deleted while enabled, so only the deletion can refuse the token.
    row.soft_delete()
    test_db.commit()
    forget_client(test_org_id, row.client_id)

    assert not await _accepted(token)


@pytest.mark.asyncio
async def test_token_is_refused_without_a_registered_check(client_and_token):
    _, token = client_and_token
    client_token_hook.reset_client_token_check()

    assert not await _accepted(token)


def test_verify_endpoint_follows_the_client(client, test_db, test_org_id, client_and_token):
    row, token = client_and_token
    assert client.post("/auth/verify", json={"session_token": token}).status_code == 200

    _rotate_client(test_db, test_org_id, str(row.id))

    assert client.post("/auth/verify", json={"session_token": token}).status_code == 401
