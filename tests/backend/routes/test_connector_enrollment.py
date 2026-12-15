"""connect_agent: a one-use code a local agent's CLI trades for its project key."""

from __future__ import annotations

import re
import uuid

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.auth.principal import AuthKind
from rhesis.backend.app.models.token import Token
from rhesis.backend.app.services.connector import enrollment
from tests.backend.fixtures.fake_redis import fake_redis_manager

CODE = re.compile(r"^RH-[2-9A-HJ-NP-Z]{4}-[2-9A-HJ-NP-Z]{4}$")


@pytest.fixture
def redis():
    with fake_redis_manager() as fake:
        yield fake


@pytest.fixture(autouse=True)
def project_check_uses_test_db(test_db, monkeypatch):
    """The X-Project-Id check opens its own session, which can't see uncommitted rows."""
    from contextlib import contextmanager

    from rhesis.backend.app import dependencies

    @contextmanager
    def _same_session(*_args, **_kwargs):
        yield test_db

    monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _same_session)


@pytest.fixture
def project(authenticated_client, test_db):
    """Made through the API, so membership is set up the way it is for real."""
    response = authenticated_client.post(
        "/projects/", json={"name": f"support-agent-{uuid.uuid4().hex[:6]}"}
    )
    assert response.status_code == 200, response.text
    return test_db.query(models.Project).filter(models.Project.id == response.json()["id"]).one()


def _create(client, project):
    return client.post("/connector/enrollments", headers={"X-Project-Id": str(project.id)})


def test_create_returns_a_code_and_the_command(authenticated_client, redis, project):
    response = _create(authenticated_client, project)
    assert response.status_code == 200, response.text
    body = response.json()
    assert CODE.match(body["code"])
    assert body["expires_in_s"] == 600
    command = f"uvx --python 3.12 --from rhesis-sdk rhesis connect --code {body['code']}"
    assert body["command"] == command
    assert body["env"] == ["RHESIS_API_KEY", "RHESIS_BASE_URL", "RHESIS_PROJECT_ID"]
    # Stored under a hash: the code itself is not a key in the store.
    assert all(body["code"] not in key for key in redis.data)
    assert list(redis.ttls.values()) == [600]


def test_create_needs_a_project(authenticated_client, redis):
    response = authenticated_client.post("/connector/enrollments")
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "no_project"


def test_redeem_once_gives_a_project_bound_key(
    authenticated_client, client, redis, project, test_db
):
    code = _create(authenticated_client, project).json()["code"]
    client.headers.pop("Authorization", None)
    response = client.post("/connector/enrollments/redeem", json={"code": code.lower()})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["api_key"].startswith("rh-")
    assert body["project_id"] == str(project.id)
    assert body["project_name"] == project.name
    assert response.headers["cache-control"] == "no-store"
    row = test_db.query(Token).filter(Token.name == f"Agent in {project.name}").one()
    assert row.project_id == project.id
    # Everything but making keys, so no key outlives what enrolled it.
    assert "test_run:execute" in row.scopes and "token:create" not in row.scopes

    again = client.post("/connector/enrollments/redeem", json={"code": code})
    assert again.status_code == 410
    assert again.json()["detail"]["code"] == "enrollment_invalid"


@pytest.mark.parametrize("code", ["", "RH-AAAA", "RH-0000-0000", "nonsense"])
def test_bad_codes_are_refused(client, redis, code):
    response = client.post("/connector/enrollments/redeem", json={"code": code})
    assert response.status_code == 410


def test_store_down(client):
    with fake_redis_manager(available=False):
        response = client.post("/connector/enrollments/redeem", json={"code": "RH-AAAA-BBBB"})
    assert response.status_code == 503


def test_a_scoped_credential_enrolls_a_scoped_key():
    principal = type(
        "P", (), {"kind": AuthKind.TOKEN, "scopes": frozenset({"testset:read", "endpoint:read"})}
    )()
    assert enrollment.token_scopes(principal) == ["endpoint:read", "testset:read"]
    session = type("P", (), {"kind": AuthKind.SESSION, "scopes": None})()
    assert enrollment.token_scopes(session) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("RH-7Q4M-2KXD", "RH-7Q4M-2KXD"),
        ("rh 7q4m 2kxd", "RH-7Q4M-2KXD"),
        ("7Q4M2KXD", "RH-7Q4M-2KXD"),
        ("RH-7Q4M", ""),
    ],
)
def test_normalise_code(raw, expected):
    assert enrollment.normalise_code(raw) == expected


def test_create_for_another_language_adds_otlp_and_the_bridge(authenticated_client, redis, project):
    response = authenticated_client.post(
        "/connector/enrollments?runtime=other", headers={"X-Project-Id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["command"].endswith(f"--code {body['code']} --otlp")
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" in body["env"]
    assert body["otlp"]["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"].endswith("/telemetry")
    assert body["otlp"]["env"]["OTEL_RESOURCE_ATTRIBUTES"] == "deployment.environment=local"
    assert body["bridge"]["file"] == "rhesis_bridge.py"
    compile(body["bridge"]["code"], "rhesis_bridge.py", "exec")
    assert "@endpoint()" in body["bridge"]["code"]
    assert "client.connect()" in body["bridge"]["code"]


def test_create_for_python_leaves_out_the_other_language_parts(
    authenticated_client, redis, project
):
    body = _create(authenticated_client, project).json()
    assert "otlp" not in body and "bridge" not in body
