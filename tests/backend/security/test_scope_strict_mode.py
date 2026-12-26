"""RHESIS_SCOPE_STRICT_MODE turns a forgotten organization binding into an error."""

import uuid

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import aliased, joinedload

from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session, set_session_variables
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.scope_events import UnboundScopeError
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.token import Token
from rhesis.backend.app.models.user import User
from rhesis.backend.app.scope import bypass_tenant_filter

_ORG = str(uuid.uuid4())


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("RHESIS_SCOPE_STRICT_MODE", "1")
    with SessionLocal() as session:
        yield session


@pytest.fixture
def backend_env(monkeypatch):
    def _set(value):
        monkeypatch.setenv("BACKEND_ENV", value)
        get_application_settings.cache_clear()

    yield _set
    get_application_settings.cache_clear()


_test_alias = aliased(Test)


@pytest.mark.integration
@pytest.mark.parametrize(
    "statement",
    [
        select(Test),
        select(Test.id),
        select(func.count()).select_from(Test),
        select(_test_alias.id),
        select(User.id).where(User.id.in_(select(Test.user_id))),
        select(User.id).join(TestRun, TestRun.user_id == User.id),
        select(select(Test.id).subquery()),
        update(Test).values(priority=1),
    ],
    ids=["entity", "column", "count", "alias", "subquery", "join", "derived", "update"],
)
def test_an_unbound_tenant_query_raises(db, statement):
    with pytest.raises(UnboundScopeError, match="test"):
        db.execute(statement)


@pytest.mark.integration
def test_a_joined_load_is_not_checked(db):
    """Known gap: the statement names only the table it selects from."""
    statement = select(User).options(joinedload(User.test_runs)).limit(1)
    assert "test_run" in str(statement)
    db.execute(statement).unique().all()


@pytest.mark.integration
def test_the_legacy_query_api_raises(db):
    with pytest.raises(UnboundScopeError):
        db.query(Test).first()


@pytest.mark.integration
@pytest.mark.parametrize("model", [Organization, User, Token])
def test_tables_read_before_an_organization_is_known_do_not_raise(db, model):
    db.execute(select(model).limit(1)).all()


@pytest.mark.integration
@pytest.mark.parametrize("bind", [bind_scope_to_session, set_session_variables])
def test_a_bound_session_does_not_raise(db, bind):
    bind(db, _ORG, str(uuid.uuid4()))

    assert db.query(Test).all() == []


@pytest.mark.integration
def test_bypass_turns_the_check_off(db):
    with bypass_tenant_filter():
        assert db.query(Test).all() == []


@pytest.mark.integration
def test_off_returns_no_rows(db, monkeypatch):
    monkeypatch.delenv("RHESIS_SCOPE_STRICT_MODE")

    assert db.query(Test).all() == []


@pytest.mark.integration
def test_the_kill_switch_wins(db, monkeypatch, backend_env):
    backend_env("local")
    monkeypatch.setenv("RHESIS_DISABLE_SCOPE_LISTENER", "1")

    assert db.query(Test).all() == []


@pytest.mark.integration
@pytest.mark.parametrize("env", ["production", "staging"])
def test_ignored_on_hosted_deployments(db, backend_env, env):
    backend_env(env)

    assert db.query(Test).all() == []
