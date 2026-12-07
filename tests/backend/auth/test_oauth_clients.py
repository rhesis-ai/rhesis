"""Client ID Metadata Document checks: redirect URIs, first-party clients, the issuer."""

from __future__ import annotations

import pytest

from rhesis.backend.app.auth.constants import OAuthScope
from rhesis.backend.app.auth.oauth_clients import (
    OAuthClient,
    first_party_clients,
    is_local_instance_client,
    redirect_uri_allowed,
    same_origin_as_issuer,
)
from rhesis.backend.app.config.settings import get_auth_settings
from rhesis.backend.app.services.oauth_server import issuer_for, www_authenticate

CLIENT = OAuthClient(
    client_id="https://agent.example/c.json",
    name="Agent",
    uri=None,
    redirect_uris=("http://127.0.0.1/callback", "https://agent.example/cb?x=1"),
    first_party=False,
    scopes=frozenset({OAuthScope.FULL}),
)


@pytest.mark.parametrize(
    ("uri", "allowed"),
    [
        ("http://127.0.0.1/callback", True),
        ("http://127.0.0.1:61234/callback", True),
        ("https://agent.example/cb?x=1", True),
        ("http://localhost:61234/callback", False),  # another host than registered
        ("http://127.0.0.1:61234/callback/", False),
        ("http://127.0.0.1:61234/callback?x=1", False),
        ("https://127.0.0.1:61234/callback", False),
        ("https://agent.example/cb", False),
        ("https://agent.example/cb?x=1#f", False),
        ("http://127.0.0.1:notaport/callback", False),
        ("http://a@127.0.0.1:1/callback", False),
        ("", False),
    ],
)
def test_redirect_uri_allowed(uri, allowed):
    assert redirect_uri_allowed(CLIENT, uri) is allowed


def test_first_party_clients_on_a_loopback_alias():
    issuer = "http://localhost:8080"
    assert is_local_instance_client(f"{issuer}/oauth/clients/local-instance.json", issuer)
    assert is_local_instance_client(
        "http://127.0.0.1:8080/oauth/clients/local-instance.json", issuer
    )
    assert not is_local_instance_client("http://localhost:8080/oauth/clients/cli.json", issuer)
    # A public issuer never treats a loopback id as its own.
    assert not is_local_instance_client(
        "http://127.0.0.1:8080/oauth/clients/local-instance.json", "https://api.rhesis.ai"
    )


def test_first_party_scopes():
    clients = first_party_clients("https://api.example")
    cli = clients["https://api.example/oauth/clients/cli.json"]
    local = clients["https://api.example/oauth/clients/local-instance.json"]
    assert OAuthScope.MODELS not in cli.scopes
    assert local.scopes == frozenset({OAuthScope.MODELS})


@pytest.mark.parametrize(
    ("url", "same"),
    [
        ("https://api.example/mcp", True),
        ("https://api.example:444/mcp", False),
        ("http://api.example/mcp", False),
        ("https://evil.example/mcp", False),
    ],
)
def test_same_origin_as_issuer(url, same):
    assert same_origin_as_issuer(url, "https://api.example") is same


def test_loopback_aliases_share_an_origin():
    assert same_origin_as_issuer("http://127.0.0.1:8080/mcp", "http://localhost:8080")
    assert not same_origin_as_issuer("http://127.0.0.1:9090/mcp", "http://localhost:8080")


def test_issuer_needs_configuration_off_loopback(monkeypatch):
    monkeypatch.setattr(get_auth_settings(), "public_api_url", None)
    assert issuer_for("https", "api.evil.example") is None
    assert issuer_for("http", "localhost:8080") == "http://localhost:8080"
    assert issuer_for("http", "[::1]:8080") == "http://[::1]:8080"
    assert issuer_for("https", "localhost:8080") is None
    monkeypatch.setattr(get_auth_settings(), "public_api_url", "https://api.example")
    assert issuer_for("http", "anything") == "https://api.example"
    assert www_authenticate(None) is None
