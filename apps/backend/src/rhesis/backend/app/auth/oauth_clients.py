"""OAuth clients, identified by Client ID Metadata Documents (CIMD).

A ``client_id`` is an https URL to a JSON document that names the client and
lists its redirect URIs (draft-ietf-oauth-client-id-metadata-document, the MCP
2025-11-25 recommendation). There is no registration: the document is fetched
at consent time. The two first-party clients are served by this API and are
never fetched.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from rhesis.backend.app.auth.constants import OAuthScope
from rhesis.backend.app.utils.ssrf_http_client import SSRFError, guarded_async_client

logger = logging.getLogger(__name__)

CLI_CLIENT_PATH = "/oauth/clients/cli.json"
LOCAL_INSTANCE_CLIENT_PATH = "/oauth/clients/local-instance.json"
CLOUD_LINK_CALLBACK_PATH = "/platform/cloud_link/callback"

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_FETCH_TIMEOUT_SECONDS = 5.0
_MAX_DOCUMENT_BYTES = 16 * 1024
_CACHE_TTL_SECONDS = 300
_CACHE_MAX_ENTRIES = 256

# `read` is not offered until core enforces token scopes; without EE RBAC it would
# read as a promise the server doesn't keep.
_SIGN_IN_SCOPES = frozenset({OAuthScope.FULL})


class OAuthClientError(Exception):
    """The client or its redirect URI can't be trusted. Never redirect on this."""


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    name: str
    uri: str | None
    redirect_uris: tuple[str, ...]
    first_party: bool
    scopes: frozenset[OAuthScope]

    def document(self) -> dict:
        return {
            "client_id": self.client_id,
            "client_name": self.name,
            "client_uri": self.uri,
            "redirect_uris": list(self.redirect_uris),
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }


def first_party_clients(issuer: str) -> dict[str, OAuthClient]:
    """The clients this API publishes itself, keyed by client id."""
    cli = OAuthClient(
        client_id=f"{issuer}{CLI_CLIENT_PATH}",
        name="Rhesis CLI",
        uri="https://docs.rhesis.ai",
        redirect_uris=("http://127.0.0.1/callback", "http://localhost/callback"),
        first_party=True,
        scopes=_SIGN_IN_SCOPES,
    )
    local = OAuthClient(
        client_id=f"{issuer}{LOCAL_INSTANCE_CLIENT_PATH}",
        name="Rhesis on this computer",
        uri="https://docs.rhesis.ai",
        redirect_uris=(
            f"http://127.0.0.1{CLOUD_LINK_CALLBACK_PATH}",
            f"http://localhost{CLOUD_LINK_CALLBACK_PATH}",
        ),
        first_party=True,
        scopes=frozenset({OAuthScope.MODELS}),
    )
    return {cli.client_id: cli, local.client_id: local}


def _first_party(client_id: str, issuer: str) -> OAuthClient | None:
    """A first-party client by its id. On a loopback issuer any loopback origin counts,
    since ``localhost`` and ``127.0.0.1`` reach the same local instance."""
    known = first_party_clients(issuer)
    if client_id in known:
        return known[client_id]
    asked = urlsplit(client_id)
    if asked.scheme == "http" and asked.hostname in LOOPBACK_HOSTS:
        if urlsplit(issuer).hostname in LOOPBACK_HOSTS:
            return first_party_clients(f"http://{asked.netloc}").get(client_id)
    return None


def same_origin_as_issuer(url: str, issuer: str) -> bool:
    """Whether *url* is on the issuer's origin; loopback aliases on one port count as one."""
    asked, ours = urlsplit(url), urlsplit(issuer)
    if (asked.scheme, asked.netloc) == (ours.scheme, ours.netloc):
        return True
    return (
        asked.scheme == ours.scheme == "http"
        and asked.hostname in LOOPBACK_HOSTS
        and ours.hostname in LOOPBACK_HOSTS
        and asked.port == ours.port
    )


def is_local_instance_client(client_id: str, issuer: str) -> bool:
    client = _first_party(client_id, issuer)
    return client is not None and OAuthScope.MODELS in client.scopes


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _check_client_id_url(client_id: str) -> None:
    parts = urlsplit(client_id)
    if parts.scheme != "https" or not parts.hostname:
        raise OAuthClientError("client_id must be an https URL")
    if parts.username or parts.password or parts.fragment:
        raise OAuthClientError("client_id must not carry credentials or a fragment")
    if parts.path in ("", "/") or _is_ip_literal(parts.hostname):
        raise OAuthClientError("client_id must name a document on a host")


_cache: dict[str, tuple[float, OAuthClient]] = {}


async def _fetch_document(client_id: str) -> dict:
    """GET the metadata document: public addresses only, no redirects, size-capped."""
    try:
        async with guarded_async_client(
            allow_private=False, timeout=_FETCH_TIMEOUT_SECONDS, follow_redirects=False
        ) as http:
            async with http.stream(
                "GET", client_id, headers={"Accept": "application/json"}
            ) as response:
                if response.status_code != 200:
                    raise OAuthClientError("client metadata document not found")
                body = b""
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > _MAX_DOCUMENT_BYTES:
                        raise OAuthClientError("client metadata document too large")
    except (SSRFError, OSError) as exc:
        raise OAuthClientError("client metadata document unreachable") from exc
    except OAuthClientError:
        raise
    except Exception as exc:  # httpx transport errors
        raise OAuthClientError("client metadata document unreachable") from exc
    try:
        document = json.loads(body)
    except ValueError as exc:
        raise OAuthClientError("client metadata document is not JSON") from exc
    if not isinstance(document, dict):
        raise OAuthClientError("client metadata document is not an object")
    return document


def _client_from_document(client_id: str, document: dict) -> OAuthClient:
    if document.get("client_id") != client_id:
        raise OAuthClientError("client metadata document names another client")
    auth_method = document.get("token_endpoint_auth_method", "none")
    if auth_method != "none":
        raise OAuthClientError("only public clients are supported")
    redirect_uris = document.get("redirect_uris")
    if (
        not isinstance(redirect_uris, list)
        or not redirect_uris
        or not all(isinstance(u, str) for u in redirect_uris)
    ):
        raise OAuthClientError("client metadata document lists no redirect_uris")
    if not all(is_safe_redirect_uri(u) for u in redirect_uris):
        raise OAuthClientError("redirect_uris must be https, or http on localhost")
    name = document.get("client_name")
    uri = document.get("client_uri")
    return OAuthClient(
        client_id=client_id,
        name=(name if isinstance(name, str) and name.strip() else urlsplit(client_id).hostname)[
            :255
        ],
        uri=uri if isinstance(uri, str) and uri.startswith("https://") else None,
        redirect_uris=tuple(redirect_uris),
        first_party=False,
        scopes=_SIGN_IN_SCOPES,
    )


async def resolve_client(client_id: str, issuer: str) -> OAuthClient:
    """Return the client for *client_id*, fetching its document when it isn't ours."""
    known = _first_party(client_id, issuer)
    if known is not None:
        return known
    _check_client_id_url(client_id)
    cached = _cache.get(client_id)
    if cached and time.monotonic() - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]
    client = _client_from_document(client_id, await _fetch_document(client_id))
    if len(_cache) >= _CACHE_MAX_ENTRIES:
        _cache.clear()
    _cache[client_id] = (time.monotonic(), client)
    return client


def _is_loopback(parts) -> bool:
    return parts.scheme == "http" and (parts.hostname or "") in LOOPBACK_HOSTS


def is_safe_redirect_uri(uri: str) -> bool:
    """https anywhere, or http on loopback; nothing a browser would run or hand to an app.

    Private-use schemes (``cursor://``) are refused: the agents we support use loopback,
    and an app scheme can't be told apart from ``javascript:`` by its look alone.
    """
    if not isinstance(uri, str) or not uri or "#" in uri or any(ord(c) < 0x21 for c in uri):
        return False
    try:
        parts = urlsplit(uri)
        parts.port  # noqa: B018 - raises on a malformed port
    except ValueError:
        return False
    if parts.username or parts.password or not parts.hostname:
        return False
    return parts.scheme == "https" or _is_loopback(parts)


def redirect_uri_allowed(client: OAuthClient, redirect_uri: str) -> bool:
    """Exact match, except a loopback URI may use any port (RFC 8252 7.3)."""
    if not is_safe_redirect_uri(redirect_uri):
        return False
    if redirect_uri in client.redirect_uris:
        return True
    asked = urlsplit(redirect_uri)
    if not _is_loopback(asked):
        return False
    for registered in client.redirect_uris:
        known = urlsplit(registered)
        if (
            _is_loopback(known)
            and known.hostname == asked.hostname
            and known.path == asked.path
            and known.query == asked.query
        ):
            return True
    return False
