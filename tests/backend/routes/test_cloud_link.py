"""A local instance gets its platform key by signing in to Rhesis cloud."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from rhesis.backend.app.config.settings import get_application_settings, get_auth_settings
from rhesis.backend.app.services import cloud_link
from tests.backend.fixtures.fake_redis import fake_redis_manager

CLOUD = "https://api.rhesis.example"


@pytest.fixture(autouse=True)
def platform_routes_on(monkeypatch):
    monkeypatch.setattr(get_application_settings(), "enable_rhesis_key", True)


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(get_auth_settings(), "public_api_url", "http://localhost:8080")


@pytest.fixture
def cloud(monkeypatch):
    async def endpoints():
        return cloud_link.CloudEndpoints(
            issuer=CLOUD,
            authorization_endpoint="https://app.rhesis.example/oauth/authorize",
            token_endpoint=f"{CLOUD}/oauth/token",
        )

    monkeypatch.setattr(cloud_link, "_cloud_endpoints", endpoints)


@pytest.fixture
def redis():
    with fake_redis_manager() as fake:
        yield fake


def _start(client) -> dict:
    response = client.post("/platform/cloud_link/start")
    assert response.status_code == 200, response.text
    return parse_qs(urlsplit(response.json()["authorize_url"]).query)


def test_start_points_at_the_cloud_consent_page(authenticated_client, local, cloud, redis):
    query = _start(authenticated_client)
    assert query["client_id"] == [f"{CLOUD}/oauth/clients/local-instance.json"]
    assert query["redirect_uri"] == ["http://localhost:8080/platform/cloud_link/callback"]
    assert query["scope"] == ["models"]
    assert query["code_challenge_method"] == ["S256"]
    assert list(redis.ttls.values()) == [600]


def test_start_only_on_this_computer(authenticated_client, cloud, redis, monkeypatch):
    monkeypatch.setattr(get_auth_settings(), "public_api_url", "https://rhesis.company.example")
    response = authenticated_client.post("/platform/cloud_link/start")
    assert response.status_code == 502
    assert "on this computer" in response.json()["detail"]


def test_callback_stores_the_key_once(
    authenticated_client, client, local, cloud, redis, monkeypatch
):
    state = _start(authenticated_client)["state"][0]
    stored = {}

    async def exchange(pending, code):
        assert code == "the-code"
        assert pending["redirect_uri"].endswith("/platform/cloud_link/callback")
        return "rh-linked-key"

    def store_key(db, pending, key):
        stored[pending["organization_id"]] = key

    monkeypatch.setattr(cloud_link, "exchange", exchange)
    monkeypatch.setattr(cloud_link, "store_key", store_key)
    client.headers.pop("Authorization", None)
    first = client.get(
        "/platform/cloud_link/callback",
        params={"state": state, "code": "the-code"},
        follow_redirects=False,
    )
    assert first.status_code in (302, 307)
    assert first.headers["location"].endswith("/models?cloud_link=linked")
    assert list(stored.values()) == ["rh-linked-key"]

    replay = client.get(
        "/platform/cloud_link/callback",
        params={"state": state, "code": "the-code"},
        follow_redirects=False,
    )
    assert replay.headers["location"].endswith("/models?cloud_link=failed")


@pytest.mark.parametrize(
    "params",
    [{"state": "unknown", "code": "c"}, {"code": "c"}, {"state": "s", "error": "access_denied"}],
)
def test_callback_failures_store_nothing(client, local, redis, params, monkeypatch):
    def never(*_):
        raise AssertionError("stored")

    monkeypatch.setattr(cloud_link, "store_key", never)
    response = client.get("/platform/cloud_link/callback", params=params, follow_redirects=False)
    assert response.headers["location"].endswith("/models?cloud_link=failed")


def test_cancelled_consent_spends_the_state(authenticated_client, client, local, cloud, redis):
    state = _start(authenticated_client)["state"][0]
    client.get(
        "/platform/cloud_link/callback",
        params={"state": state, "error": "access_denied"},
        follow_redirects=False,
    )
    assert redis.data == {}


@pytest.mark.asyncio
async def test_exchange_only_accepts_an_rh_key(monkeypatch):
    class Response:
        def __init__(self, status, body):
            self.status_code, self._body = status, body

        def json(self):
            return self._body

    class Client:
        answer = Response(200, {"access_token": "eyJ.not.a.key"})

        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, url, data):
            assert data["grant_type"] == "authorization_code" and data["code_verifier"]
            return self.answer

    monkeypatch.setattr(cloud_link.httpx, "AsyncClient", Client)
    pending = {
        "redirect_uri": "r",
        "client_id": "c",
        "code_verifier": "v",
        "token_endpoint": f"{CLOUD}/oauth/token",
    }
    assert await cloud_link.exchange(pending, "code") is None
    Client.answer = Response(400, {"error": "invalid_grant"})
    assert await cloud_link.exchange(pending, "code") is None
    Client.answer = Response(200, {"access_token": "rh-abc"})
    assert await cloud_link.exchange(pending, "code") == "rh-abc"


@pytest.mark.asyncio
async def test_cloud_must_identify_itself(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"issuer": "https://impostor.example", "authorization_endpoint": "a"}

    class Client:
        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def get(self, url):
            return Response()

    monkeypatch.setattr(cloud_link.httpx, "AsyncClient", Client)
    with pytest.raises(cloud_link.CloudLinkError):
        await cloud_link._cloud_endpoints()
