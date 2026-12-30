"""Connecting a tool on the provider's approval page, and renewing its access."""

import json
import time
import uuid
from functools import partial
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import update

from rhesis.backend.app import models
from rhesis.backend.app.services.tool import oauth
from rhesis.backend.app.services.tool.exceptions import ToolConfigurationError
from rhesis.backend.app.services.tool.mcp.config import _get_mcp_tool_config
from rhesis.backend.app.services.tool.rest.atlassian_mcp import ATLASSIAN_ISSUER
from rhesis.backend.app.services.tool.rest.config import get_rest_client
from rhesis.backend.app.services.tool.rest.health import _resolve_health_check_target
from rhesis.backend.app.services.tool.rest.notion import NotionRestClient
from tests.backend.fixtures.fake_redis import fake_redis_manager

ISSUER = "https://mcp.linear.app"


class FakeLinear:
    """Linear's authorization server, as far as the flow touches it."""

    def __init__(self):
        self.issuer = ISSUER
        self.token_status = 200
        self.secret: dict[str, str] = {}
        self.scope = None  # left out of the answer, as a server may
        self.registrations: list[dict] = []
        self.token_forms: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == f"/.well-known/oauth-authorization-server{urlsplit(self.issuer).path}":
            return httpx.Response(
                200,
                json={
                    "issuer": self.issuer,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "registration_endpoint": f"{ISSUER}/register",
                },
            )
        if path == "/register":
            self.registrations.append(json.loads(request.content))
            return httpx.Response(201, json={"client_id": "client-1", **self.secret})
        assert path == "/token"
        form = {key: value[0] for key, value in parse_qs(request.content.decode()).items()}
        self.token_forms.append(form)
        if self.token_status != 200:
            return httpx.Response(self.token_status, json={"error": "invalid_grant"})
        number = len(self.token_forms)
        return httpx.Response(
            200,
            json={
                "access_token": f"access-{number}",
                "refresh_token": f"refresh-{number}",
                "expires_in": 86100,
                **({"scope": self.scope} if self.scope else {}),
            },
        )


@pytest.fixture
def linear(monkeypatch):
    fake = FakeLinear()
    transport = httpx.MockTransport(fake.handle)

    def post(url, *, timeout, **kwargs):
        with httpx.Client(transport=transport) as http:
            return http.post(url, **kwargs)

    monkeypatch.setattr(oauth.httpx, "AsyncClient", partial(httpx.AsyncClient, transport=transport))
    monkeypatch.setattr(oauth.httpx, "post", post)
    return fake


@pytest.fixture
def redis():
    with fake_redis_manager() as fake:
        yield fake


@pytest.fixture
def linear_type(test_db, test_org_id, authenticated_user_id):
    row = models.TypeLookup(
        type_name="ToolProviderType",
        type_value="linear",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(row)
    test_db.commit()
    return row


@pytest.fixture
def make_tool(test_db, test_org_id, authenticated_user_id, linear_type):
    def make(expires_in: int | None):
        connection = {
            "client_id": "client-1",
            "token_endpoint": f"{ISSUER}/token",
            "refresh_token": "refresh-0",
            "expires_at": int(time.time()) + expires_in if expires_in is not None else None,
        }
        tool = models.Tool(
            name="Linear",
            tool_provider_type_id=linear_type.id,
            credentials=json.dumps({"LINEAR_API_TOKEN": "access-0"}),
            oauth=json.dumps(connection),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(tool)
        test_db.commit()
        return tool

    return make


def _start(client, linear_type) -> dict:
    response = client.post(
        "/tools/connect/start",
        json={"name": "Our Linear", "tool_provider_type_id": str(linear_type.id)},
    )
    assert response.status_code == 200, response.text
    return _query(response)


def _query(response) -> dict:
    query = parse_qs(urlsplit(response.json()["authorize_url"]).query)
    return {key: value[0] for key, value in query.items()}


def _finish(client, state: str, **extra):
    return client.post("/tools/connect/finish", json={"state": state, "code": "code-1", **extra})


# --- connecting -----------------------------------------------------------


def test_connecting_creates_a_working_tool(
    authenticated_client, test_db, test_org_id, linear, redis, linear_type
):
    query = _start(authenticated_client, linear_type)
    assert query["scope"] == "read"
    assert query["code_challenge_method"] == "S256"
    assert query["resource"] == f"{ISSUER}/mcp/readonly"
    assert query["redirect_uri"].endswith("/tools/connect")
    assert linear.registrations[0]["redirect_uris"] == [query["redirect_uri"]]

    response = _finish(authenticated_client, query["state"], iss=ISSUER)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["name"], body["auth_kind"]) == ("Our Linear", "oauth2")
    assert "access-1" not in response.text and "refresh-1" not in response.text
    assert linear.token_forms[0]["redirect_uri"] == query["redirect_uri"]
    assert linear.token_forms[0]["code_verifier"]

    client, _, _ = _get_mcp_tool_config(test_db, body["id"], test_org_id)
    assert client.transport_params["headers"]["Authorization"] == "Bearer access-1"

    detail = authenticated_client.get(f"/tools/{body['id']}").json()
    assert detail["auth_kind"] == "oauth2"
    assert not {"oauth", "credentials"} & set(detail)


def test_an_approval_works_once(authenticated_client, linear, redis, linear_type):
    state = _start(authenticated_client, linear_type)["state"]
    assert _finish(authenticated_client, state).status_code == 200
    assert _finish(authenticated_client, state).status_code == 400
    assert len(linear.token_forms) == 1


@pytest.fixture
def make_type(test_db, test_org_id, authenticated_user_id):
    def make(provider: str):
        row = models.TypeLookup(
            type_name="ToolProviderType",
            type_value=provider,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(row)
        test_db.commit()
        return row

    return make


@pytest.mark.parametrize("provider, registrations", [("gitlab", 1), ("linear", 2)])
def test_only_gitlab_shares_a_registration(
    authenticated_client, linear, redis, make_type, provider, registrations
):
    linear.issuer = "https://gitlab.com" if provider == "gitlab" else ISSUER
    provider_type = make_type(provider)
    first, second = (_start(authenticated_client, provider_type) for _ in range(2))
    assert first["state"] != second["state"]
    assert len(linear.registrations) == registrations


def test_a_client_secret_is_kept_and_used(
    authenticated_client, test_db, test_org_id, linear, redis, make_type
):
    linear.issuer = "https://auth.monday.com/mcp"
    linear.secret = {"client_secret": "secret-1"}
    query = _start(authenticated_client, make_type("monday"))
    # Reading only: Rhesis never changes anything in monday.com.
    assert all(scope.endswith(":read") for scope in query["scope"].split())
    assert "secret-1" not in str(query)

    finished = _finish(authenticated_client, query["state"], iss=linear.issuer)
    assert finished.status_code == 200, finished.text
    assert "secret-1" not in finished.text
    tool = test_db.get(models.Tool, uuid.UUID(finished.json()["id"]))
    tool.oauth = json.dumps({**json.loads(tool.oauth), "expires_at": int(time.time()) + 60})
    test_db.commit()
    oauth.renew_if_needed(test_db, tool)
    assert [form["client_secret"] for form in linear.token_forms] == ["secret-1", "secret-1"]
    assert json.loads(tool.oauth)["client_secret"] == "secret-1"


@pytest.mark.parametrize("provider", ["gitlab", "linear"])
def test_connecting_needs_the_store(authenticated_client, linear, make_type, provider):
    linear.issuer = "https://gitlab.com" if provider == "gitlab" else ISSUER
    body = {"name": "Ours", "tool_provider_type_id": str(make_type(provider).id)}
    with fake_redis_manager(available=False):
        response = authenticated_client.post("/tools/connect/start", json=body)
    assert response.status_code == 502
    assert "unavailable right now" in response.json()["detail"]


def test_an_approval_is_only_for_who_started_it(authenticated_client, linear, redis, linear_type):
    state = _start(authenticated_client, linear_type)["state"]
    (key,) = redis.data
    pending = json.loads(redis.data[key])
    redis.data[key] = json.dumps({**pending, "user_id": str(uuid.uuid4())})
    assert _finish(authenticated_client, state).status_code == 400
    assert linear.token_forms == []


def test_an_answer_from_another_server_is_refused(authenticated_client, linear, redis, linear_type):
    state = _start(authenticated_client, linear_type)["state"]
    response = _finish(authenticated_client, state, iss="https://evil.example")
    assert response.status_code == 400
    assert linear.token_forms == []


def test_a_refused_code_creates_nothing(authenticated_client, test_db, linear, redis, linear_type):
    state = _start(authenticated_client, linear_type)["state"]
    linear.token_status = 400
    assert _finish(authenticated_client, state).status_code == 400
    assert test_db.query(models.Tool).filter_by(name="Our Linear").count() == 0


def test_start_fails_clearly_when_the_provider_is_wrong(
    authenticated_client, linear, redis, linear_type
):
    linear.issuer = "https://evil.example"
    response = authenticated_client.post(
        "/tools/connect/start",
        json={"name": "Our Linear", "tool_provider_type_id": str(linear_type.id)},
    )
    assert response.status_code == 502
    assert "Could not reach Linear" in response.json()["detail"]


def test_reconnecting_keeps_the_tool(authenticated_client, test_db, linear, redis, make_tool):
    tool = make_tool(expires_in=-1)
    response = authenticated_client.post(f"/tools/{tool.id}/reconnect")
    assert response.status_code == 200, response.text
    finished = _finish(authenticated_client, _query(response)["state"])
    assert finished.json()["id"] == str(tool.id)
    test_db.refresh(tool)
    assert json.loads(tool.credentials) == {"LINEAR_API_TOKEN": "access-1"}
    assert json.loads(tool.oauth)["refresh_token"] == "refresh-1"


def test_write_access_is_asked_for_and_kept(
    authenticated_client, test_db, test_org_id, linear, redis, make_tool
):
    tool = make_tool(expires_in=-1)
    assert tool.needs_write_approval
    # The second time is an ordinary Reconnect, which must not take the access away.
    for body in ({"write": True}, None):
        query = _query(authenticated_client.post(f"/tools/{tool.id}/reconnect", json=body))
        assert query["scope"] == "read write"
        assert query["resource"] == f"{ISSUER}/mcp"
        finished = _finish(authenticated_client, query["state"])
        assert finished.json()["needs_write_approval"] is False
        assert linear.token_forms[-1]["resource"] == f"{ISSUER}/mcp"
        test_db.refresh(tool)

    tool.oauth = json.dumps({**json.loads(tool.oauth), "expires_at": 0})
    test_db.commit()
    oauth.renew_if_needed(test_db, tool)
    assert linear.token_forms[-1]["resource"] == f"{ISSUER}/mcp"
    assert not tool.needs_write_approval


def test_write_access_turned_down_on_the_page(
    authenticated_client, test_db, linear, redis, make_tool
):
    tool = make_tool(expires_in=3600)
    linear.scope = "read"
    response = authenticated_client.post(f"/tools/{tool.id}/reconnect", json={"write": True})
    finished = _finish(authenticated_client, _query(response)["state"])
    assert finished.status_code == 400
    assert "read-only access" in finished.json()["detail"]
    test_db.refresh(tool)
    assert json.loads(tool.credentials) == {"LINEAR_API_TOKEN": "access-0"}


@pytest.mark.parametrize(
    "provider, issuer, granted, scopes",
    [
        ("jira", ATLASSIAN_ISSUER, None, {"offline_access", "write:jira:agent-interface"}),
        # GitLab has one scope for everything, and it is not called write.
        ("gitlab", "https://gitlab.com", "mcp", {"mcp"}),
    ],
)
def test_connected_for_writing_from_the_start(
    authenticated_client,
    linear,
    redis,
    make_type,
    provider,
    issuer,
    granted,
    scopes,
):
    linear.issuer, linear.scope = issuer, granted
    body = {"name": "Ours", "tool_provider_type_id": str(make_type(provider).id)}
    query = _query(authenticated_client.post("/tools/connect/start", json=body))
    assert scopes <= set(query["scope"].split())
    finished = _finish(authenticated_client, query["state"])
    assert finished.status_code == 200, finished.text
    # No project is needed: people choose one for each issue.
    assert finished.json()["needs_write_approval"] is False


def test_a_provider_we_only_read_from_is_not_asked_for_more(
    authenticated_client, linear, redis, notion_tool
):
    response = authenticated_client.post(f"/tools/{notion_tool.id}/reconnect", json={"write": True})
    assert response.status_code == 502
    assert response.json()["detail"] == "Rhesis only reads from Notion."


def test_a_pasted_key_replaces_the_approval(authenticated_client, test_db, make_tool):
    tool = make_tool(expires_in=3600)
    response = authenticated_client.patch(
        f"/tools/{tool.id}", json={"credentials": {"LINEAR_API_TOKEN": "lin_api_x"}}
    )
    assert response.status_code == 200, response.text
    assert response.json()["auth_kind"] == "api_token"
    test_db.refresh(tool)
    assert tool.oauth is None


def test_renaming_keeps_the_approval(authenticated_client, make_tool):
    tool = make_tool(expires_in=3600)
    response = authenticated_client.patch(f"/tools/{tool.id}", json={"name": "Renamed"})
    assert response.json()["auth_kind"] == "oauth2"


# --- renewing -------------------------------------------------------------


def test_access_is_renewed_before_it_expires(test_db, test_org_id, linear, make_tool):
    tool = make_tool(expires_in=60)
    client, _, _ = _get_mcp_tool_config(test_db, str(tool.id), test_org_id)
    assert client.transport_params["headers"]["Authorization"] == "Bearer access-1"
    assert linear.token_forms[0]["refresh_token"] == "refresh-0"
    assert json.loads(tool.oauth)["refresh_token"] == "refresh-1"

    _get_mcp_tool_config(test_db, str(tool.id), test_org_id)
    assert len(linear.token_forms) == 1


def test_a_renewal_by_another_worker_is_not_repeated(test_db, linear, make_tool):
    tool = make_tool(expires_in=60)
    renewed = {**json.loads(tool.oauth), "expires_at": int(time.time()) + 86100}
    # What the other worker wrote after this one had read the tool.
    table = models.Tool.__table__
    test_db.execute(update(table).where(table.c.id == tool.id).values(oauth=json.dumps(renewed)))
    oauth.renew_if_needed(test_db, tool)
    assert linear.token_forms == []
    assert json.loads(tool.oauth) == renewed


@pytest.mark.parametrize("expires_in", [3600, None])
def test_access_that_lasts_is_left_alone(test_db, linear, make_tool, expires_in):
    oauth.renew_if_needed(test_db, make_tool(expires_in=expires_in))
    assert linear.token_forms == []


def test_a_failed_renewal_is_ignored_while_access_lasts(test_db, linear, make_tool):
    tool = make_tool(expires_in=60)
    linear.token_status = 503
    oauth.renew_if_needed(test_db, tool)
    assert json.loads(tool.credentials) == {"LINEAR_API_TOKEN": "access-0"}


@pytest.mark.parametrize(("status", "message"), [(400, "reconnect it"), (503, "Try again")])
def test_expired_access_that_cannot_be_renewed(test_db, linear, make_tool, status, message):
    tool = make_tool(expires_in=-1)
    linear.token_status = status
    with pytest.raises(ToolConfigurationError, match=message):
        oauth.renew_if_needed(test_db, tool)


# --- Notion, whose approved access has a server of its own -----------------


@pytest.fixture
def notion_tool(test_db, test_org_id, authenticated_user_id):
    provider = models.TypeLookup(
        type_name="ToolProviderType",
        type_value="notion",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(provider)
    test_db.flush()
    connection = {
        "client_id": "client-1",
        "token_endpoint": "https://mcp.notion.com/token",
        "refresh_token": "refresh-0",
        "expires_at": int(time.time()) + 60,
    }
    tool = models.Tool(
        name="Notion",
        tool_provider_type_id=provider.id,
        credentials=json.dumps({"NOTION_ACCESS_TOKEN": "access-0"}),
        oauth=json.dumps(connection),
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(tool)
    test_db.commit()
    return tool


def test_notion_access_is_renewed_for_an_import(test_db, test_org_id, linear, notion_tool):
    client = get_rest_client(test_db, str(notion_tool.id), test_org_id)
    assert client._client.transport_params["headers"] == {"Authorization": "Bearer access-1"}
    assert linear.token_forms[0]["resource"] == "https://mcp.notion.com/mcp"


def test_notion_access_is_renewed_for_a_connection_test(test_db, test_org_id, linear, notion_tool):
    _, credentials, _ = _resolve_health_check_target(
        test_db, test_org_id, tool_id=str(notion_tool.id)
    )
    assert credentials == {"NOTION_ACCESS_TOKEN": "access-1"}


def test_a_pasted_token_can_be_tested_and_replaces_notion_access(
    authenticated_client, test_db, notion_tool
):
    pasted = {"NOTION_TOKEN": "ntn_x"}
    healthy = AsyncMock(return_value={"is_authenticated": "Yes", "message": "Connected"})
    with patch.object(NotionRestClient, "health_check", healthy):
        response = authenticated_client.post(
            "/tools/test-connection", json={"tool_id": str(notion_tool.id), "credentials": pasted}
        )
    assert response.status_code == 200, response.text
    healthy.assert_awaited_once()

    response = authenticated_client.patch(f"/tools/{notion_tool.id}", json={"credentials": pasted})
    assert response.json()["auth_kind"] == "api_token"
    test_db.refresh(notion_tool)
    assert json.loads(notion_tool.credentials) == pasted
