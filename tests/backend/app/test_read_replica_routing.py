"""Read-only routes use the replica session while mutations stay on the primary."""

from contextlib import contextmanager

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, event, text

from rhesis.backend.app import database as db_module
from rhesis.backend.app import models
from rhesis.backend.app.dependencies import (
    get_read_tenant_db_session,
    get_tenant_db_session,
)
from rhesis.backend.app.main import app


def _dependency_calls(dependant, seen=None) -> set:
    if seen is None:
        seen = set()
    calls = set()
    for sub in dependant.dependencies:
        call = getattr(sub, "call", None)
        if call is None or call in seen:
            continue
        seen.add(call)
        calls.add(call)
        calls.update(_dependency_calls(sub, seen))
    return calls


def _route(method: str, path: str) -> APIRoute:
    for route in app.router.routes:
        if isinstance(route, APIRoute) and route.path == path and method in route.methods:
            return route
    raise AssertionError(f"route not found: {method} {path}")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/test_runs/"),
        ("GET", "/test_runs/{test_run_id}"),
        ("GET", "/test_sets/"),
        ("GET", "/test_sets/{test_set_identifier}"),
        ("GET", "/test_results/"),
        ("GET", "/test_results/{test_result_id}"),
        ("GET", "/projects/"),
        ("GET", "/projects/mine"),
        ("GET", "/projects/{project_id}"),
        ("GET", "/requirements/"),
        ("GET", "/requirements/{requirement_id}"),
    ],
)
def test_read_routes_use_replica_session(method, path):
    calls = _dependency_calls(_route(method, path).dependant)

    assert get_read_tenant_db_session in calls


@pytest.mark.unit
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/test_runs/"),
        ("PUT", "/test_runs/{test_run_id}"),
        ("POST", "/test_runs/{test_run_id}/comparisons"),
        ("POST", "/test_sets/"),
        ("PUT", "/test_sets/{test_set_identifier}"),
        ("POST", "/test_results/"),
        ("PUT", "/test_results/{test_result_id}"),
        ("POST", "/projects/"),
        ("PUT", "/projects/{project_id}"),
        ("POST", "/requirements/"),
        ("PUT", "/requirements/{requirement_id}"),
        ("GET", "/test_sets/{test_set_identifier}/download"),
    ],
)
def test_mutations_keep_primary_session(method, path):
    calls = _dependency_calls(_route(method, path).dependant)

    assert get_tenant_db_session in calls
    assert get_read_tenant_db_session not in calls


@pytest.mark.unit
def test_read_engine_falls_back_to_primary_when_unset():
    primary = create_engine("postgresql+psycopg://reader:secret@primary:5432/rhesis")
    try:
        assert db_module._select_read_engine(None, primary) is primary
    finally:
        primary.dispose()


@pytest.mark.unit
def test_read_engine_builds_separate_engine_when_configured():
    primary = create_engine("postgresql+psycopg://reader:secret@primary:5432/rhesis")
    replica = db_module._select_read_engine(
        "postgresql+psycopg://reader:secret@replica:5432/rhesis", primary
    )
    try:
        assert replica is not primary
        assert replica.url.host == "replica"
        assert primary.url.host == "primary"
    finally:
        replica.dispose()
        primary.dispose()


@pytest.mark.unit
def test_read_session_rolls_back_and_closes(monkeypatch):
    events: list[str] = []

    class FakeSession:
        def in_transaction(self):
            return True

        def rollback(self):
            events.append("rollback")

        def close(self):
            events.append("close")

    fake = FakeSession()
    monkeypatch.setattr(db_module, "ReadSessionLocal", lambda: fake)
    monkeypatch.setattr(db_module, "attach_current_request", lambda db: None)

    with db_module.get_read_db() as db:
        assert db is fake

    assert events == ["rollback", "close"]


@pytest.mark.unit
def test_read_tenant_scope_is_applied_without_commit(monkeypatch):
    events: list[str] = []

    class FakeSession:
        def __init__(self):
            self.info = {}
            self.statements = []

        def in_transaction(self):
            return True

        def execute(self, statement, params=None):
            self.statements.append((str(statement), params))

        def commit(self):
            events.append("commit")

    fake = FakeSession()

    @contextmanager
    def fake_get_read_db():
        try:
            yield fake
        finally:
            events.append("rollback")

    monkeypatch.setattr(db_module, "get_read_db", fake_get_read_db)

    with db_module.get_read_db_with_tenant_variables("org-1", "user-1") as db:
        assert db.info["_scope"].organization_id == "org-1"
        assert db.info["_scope"].user_id == "user-1"

    assert "commit" not in events
    assert events == ["rollback"]
    assert "_scope" not in fake.info
    assert any("set_config" in statement for statement, _ in fake.statements)


@pytest.mark.integration
def test_read_session_applies_tenant_scope_and_auto_filter(test_org_id):
    org_id = str(test_org_id)
    statements: list[tuple[str, object]] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append((statement, parameters))

    with db_module.get_read_db_with_tenant_variables(org_id, org_id) as db:
        read_engine = db.get_bind()
        event.listen(read_engine, "before_cursor_execute", capture)
        try:
            assert db.info["_scope"].organization_id == org_id
            current = db.execute(
                text("SELECT current_setting('app.current_organization', true)")
            ).scalar()
            assert current == org_id
            db.query(models.TestSet).limit(1).all()
            assert "_scope" in db.info
        finally:
            event.remove(read_engine, "before_cursor_execute", capture)
    assert "_scope" not in db.info

    assert any(
        "organization_id" in statement.lower()
        and "test_set" in statement.lower()
        and org_id in str(parameters)
        for statement, parameters in statements
    )
