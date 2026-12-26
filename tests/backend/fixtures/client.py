"""
🌐 Client Fixtures Module

This module contains FastAPI test client-related fixtures, including:
- Test client configuration
- Authenticated client setup
- Database dependency overrides

Extracted from conftest.py for better modularity and maintainability.
"""

import pytest
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection

from rhesis.backend.app.database import get_db, get_read_db
from rhesis.backend.app.dependencies import (
    get_db_session,
    get_read_tenant_db_session,
    get_tenant_db_session,
)
from rhesis.backend.app.main import app
from rhesis.backend.app.provenance import attach_current_request

from .database import TestingSessionLocal


@pytest.fixture
def client(test_db):
    """🌐 FastAPI test client with test database.

    ``test_db`` itself patches the auth-resolution path's direct ``get_db()``
    calls (see ``fixtures/database.py:patch_auth_get_db``) to share this same
    session, so requests made through this client see the session's writes
    consistently, including under savepoint isolation.
    """

    def override_get_db(connection: HTTPConnection):
        # FastAPI caches a dependency by its original callable, so get_db_session and
        # get_tenant_db_session would each get a session on the one test connection.
        # Their savepoints nest in first-use order but close in creation order, and
        # releasing the outer one drops the inner. One session per request avoids that;
        # whichever dependency opens it is torn down last and owns the commit.
        shared = getattr(connection.state, "_test_db_session", None)
        if shared is not None:
            yield shared
            return
        session = TestingSessionLocal(
            bind=test_db.get_bind(), join_transaction_mode="create_savepoint"
        )
        connection.state._test_db_session = session
        # Some tests bind ambient scope by setting test_db.info["_scope"] directly
        # (e.g. _project_scope in test_annotations.py) rather than sending a real
        # X-Project-Id header, since route tests bypass the real get_tenant_db_session
        # dependency that would read it. Copying test_db.info here -- read fresh on
        # every request, so it still respects a `with _project_scope(...):` block --
        # keeps that pattern working now that requests get their own session.
        session.info.update(test_db.info)
        # As get_db() does, so the request's writes are audited like in production.
        attach_current_request(session)
        try:
            yield session
            if session.in_transaction():
                session.commit()
        except Exception:
            if session.in_transaction():
                session.rollback()
            raise
        finally:
            session.close()

    # Override the database dependencies
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_read_db] = override_get_db
    app.dependency_overrides[get_db_session] = override_get_db
    app.dependency_overrides[get_tenant_db_session] = override_get_db
    app.dependency_overrides[get_read_tenant_db_session] = override_get_db

    with TestClient(app) as test_client:
        yield test_client

    # Clean up the override
    app.dependency_overrides.clear()


@pytest.fixture
def authenticated_client(client, rhesis_api_key):
    """🔑 FastAPI test client with authentication headers."""
    client.headers.update({"Authorization": f"Bearer {rhesis_api_key}"})
    return client


@pytest.fixture
def real_commit_client(real_commit_test_db):
    """🌐 FastAPI test client backed by ``real_commit_test_db``.

    Same DI-override wiring as ``client``, but bound to a session that really
    commits. Needed only by tests whose code under test opens a genuinely
    separate connection that no in-process patch can reach — e.g. a CLI
    entrypoint that calls ``SessionLocal()`` directly (see
    ``real_commit_test_db``'s docstring). The auth-resolution path itself no
    longer needs this split (``real_commit_test_db`` patches it too) — most
    tests should use ``owner_client``/``client`` rather than reach for this
    directly.
    """

    def override_get_db():
        yield real_commit_test_db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_read_db] = override_get_db
    app.dependency_overrides[get_db_session] = override_get_db
    app.dependency_overrides[get_tenant_db_session] = override_get_db
    app.dependency_overrides[get_read_tenant_db_session] = override_get_db

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


@pytest.fixture
def owner_client(test_db, client):
    """🔑 FastAPI test client authenticated as a fresh org owner.

    Creates an independent org + user + token (separate from the shared
    ``authenticated_client`` org) and returns a client authenticated as that
    user.  The user is set as the org's ``owner_id``, matching real onboarding.
    """
    import uuid
    from datetime import datetime

    from tests.backend.fixtures.test_setup import create_test_organization_and_user

    # Create a fresh org owner for this test
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    session_suffix = str(uuid.uuid4())[:8]
    test_org_name = f"Owner Org {timestamp}_{session_suffix}"
    test_user_email = f"owner_{timestamp}_{session_suffix}@rhesis-test.com"
    test_user_name = "Test Org Owner"

    organization, user, token = create_test_organization_and_user(
        test_db, test_org_name, test_user_email, test_user_name
    )

    # No real commit needed: client's user_utils.get_db patch (see above)
    # means the auth-resolution path shares this same savepoint-scoped
    # session, so it sees the new token without a real commit.
    client.headers.update({"Authorization": f"Bearer {token.token}"})

    return client
