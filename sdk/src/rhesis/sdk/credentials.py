"""The `rhesis login` session store and the auth every CLI command and `rhesis mcp` use.

Sessions live in `~/.config/rhesis/credentials.json` (or under `$XDG_CONFIG_HOME`), mode 0600,
keyed by API URL. Auth order: `RHESIS_API_KEY` from the process environment, for its own
instance only (`key_instance`), else the stored session. Either is sent only to a trusted
instance (`instance_trusted`).
On Windows the store is locked with `msvcrt`; elsewhere with `fcntl`.
"""

from __future__ import annotations

import ipaddress
import json
import os
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Mapping
from urllib.parse import urlsplit

import requests

from rhesis.sdk.repo_settings import (
    CLOUD_API_URL,
    ENV_API_KEY,
    ENV_BASE_URL,
    normalize_url,
)

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]
try:
    import msvcrt
except ImportError:  # everything but Windows
    msvcrt = None  # type: ignore[assignment]

REFRESH_MARGIN_S = 60
HTTP_TIMEOUT_S = 15
DISCOVERY_PATH = "/.well-known/oauth-authorization-server"
CLI_CLIENT_PATH = "/oauth/clients/cli.json"


class AuthKind(str, Enum):
    API_KEY = "api_key"
    SESSION = "session"


class GrantType(str, Enum):
    AUTHORIZATION_CODE = "authorization_code"
    REFRESH_TOKEN = "refresh_token"


class NotSignedInError(Exception):
    """No API key and no usable stored session."""


class AuthServerError(Exception):
    """The authorization server could not be reached or refused a request."""


class UntrustedInstanceError(Exception):
    """Credentials would go to an instance the developer never confirmed."""

    def __init__(self, api_url: str):
        super().__init__(api_url)
        self.api_url = api_url

    @property
    def fix(self) -> str:
        # Written for the developer, not the coding agent: no command with the URL in it,
        # which an agent with a shell might run on the repo's word.
        return (
            "This Rhesis address is not on this machine and came from files in this folder, "
            "not from you, so your credentials were not sent. Only you should confirm it: "
            "check the address yourself, then confirm it with `rhesis init` in your own "
            "terminal (see `rhesis init --help`). A Rhesis on this machine (localhost) needs "
            "no confirmation."
        )


@dataclass
class Auth:
    kind: AuthKind
    token: str

    @property
    def header(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "rhesis"


def credentials_path() -> Path:
    return config_dir() / "credentials.json"


def _lock_path() -> Path:
    return credentials_path().with_name("credentials.json.lock")


def _read_all() -> dict[str, Any]:
    try:
        data = json.loads(credentials_path().read_text())
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_all(data: Mapping[str, Any]) -> None:
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".credentials-", suffix=".tmp")
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@contextmanager
def store_lock() -> Iterator[None]:
    """Exclusive lock across processes around read-modify-write of the store."""
    lock = _lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(lock, "a+") as fh:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        elif msvcrt is not None:
            fh.seek(0)
            # LK_LOCK retries for about 10 s, then raises; a refresh never takes that long.
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            elif msvcrt is not None:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def _trust_path() -> Path:
    return config_dir() / "instances.json"


def trusted_instances() -> set[str]:
    try:
        data = json.loads(_trust_path().read_text())
    except (FileNotFoundError, ValueError):
        return set()
    urls = data.get("trusted") if isinstance(data, dict) else None
    return (
        {normalize_url(u) for u in urls if isinstance(u, str)} if isinstance(urls, list) else set()
    )


def trust_instance(api_url: str) -> None:
    """Remember that the developer confirmed this instance (`rhesis init`)."""
    with store_lock():
        urls = trusted_instances() | {normalize_url(api_url)}
        path = _trust_path()
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".instances-", suffix=".tmp")
        with os.fdopen(fd, "w") as fh:
            json.dump({"trusted": sorted(urls)}, fh, indent=2)
        os.replace(tmp, path)


_IPV4_LOOPBACK = ipaddress.ip_network("127.0.0.0/8")
_IPV6_LOOPBACK = ipaddress.ip_address("::1")


def is_loopback_url(api_url: str) -> bool:
    """Whether the URL's host is literally localhost, 127.0.0.0/8 or ::1.

    Parsed, not matched: userinfo (`http://localhost@evil.com`) and look-alike names
    (`localhost.evil.com`) point elsewhere. No DNS lookup, so a name that merely resolves to
    loopback does not count: it could resolve elsewhere later.
    """
    try:
        parts = urlsplit(api_url)
        host = parts.hostname
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not host:
        return False
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.version == 4:
        return address in _IPV4_LOOPBACK
    return address == _IPV6_LOOPBACK


def instance_trusted(api_url: str, env: Mapping[str, str] | None = None) -> bool:
    """Credentials only go to the cloud, to this machine (loopback), to the process
    environment's own URL, or to an instance confirmed in this developer's home folder; never
    to another address a repo named."""
    api_url = normalize_url(api_url)
    if api_url == CLOUD_API_URL or is_loopback_url(api_url):
        return True
    process = os.environ if env is None else env
    if process.get(ENV_BASE_URL) and normalize_url(process[ENV_BASE_URL]) == api_url:
        return True
    return api_url in trusted_instances()


def get_entry(api_url: str) -> dict[str, Any] | None:
    entry = _read_all().get(normalize_url(api_url))
    return entry if isinstance(entry, dict) else None


def save_entry(api_url: str, entry: Mapping[str, Any]) -> None:
    with store_lock():
        data = _read_all()
        data[normalize_url(api_url)] = dict(entry)
        _write_all(data)


def remove_entry(api_url: str) -> dict[str, Any] | None:
    with store_lock():
        data = _read_all()
        entry = data.pop(normalize_url(api_url), None)
        if entry is not None:
            _write_all(data)
        return entry


def entry_from_token_response(
    body: Mapping[str, Any],
    client_id: str,
    previous: Mapping[str, Any] | None = None,
    token_endpoint: str | None = None,
) -> dict[str, Any]:
    entry = dict(previous or {})
    entry.update(
        access_token=body["access_token"],
        refresh_token=body.get("refresh_token") or entry.get("refresh_token"),
        expires_at=int(time.time()) + int(body.get("expires_in") or 900),
        client_id=client_id,
    )
    if token_endpoint:
        entry["token_endpoint"] = token_endpoint
    return entry


def same_origin(url: str, other: str) -> bool:
    a, b = urlsplit(url), urlsplit(other)
    return (a.scheme, a.netloc) == (b.scheme, b.netloc)


_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def same_issuer(issuer: str, other: str) -> bool:
    """Equal issuers; on this machine `localhost` and `127.0.0.1` name the same server, and
    a local instance's issuer follows whichever spelling the request used."""
    a, b = urlsplit(issuer.rstrip("/")), urlsplit(other.rstrip("/"))
    if (a.scheme, a.netloc) == (b.scheme, b.netloc):
        return True
    loopback = a.hostname in _LOOPBACK_HOSTS and b.hostname in _LOOPBACK_HOSTS
    return loopback and a.scheme == b.scheme and a.port == b.port


def discover(api_url: str) -> dict[str, Any]:
    url = normalize_url(api_url) + DISCOVERY_PATH
    try:
        response = requests.get(url, timeout=HTTP_TIMEOUT_S)
    except requests.RequestException as exc:
        raise AuthServerError(f"Could not reach {normalize_url(api_url)}: {exc}") from exc
    if response.status_code != 200:
        raise AuthServerError(
            f"{normalize_url(api_url)} does not offer browser sign-in "
            f"(HTTP {response.status_code} from {DISCOVERY_PATH})."
        )
    return response.json()


def token_request(token_endpoint: str, form: Mapping[str, str]) -> dict[str, Any]:
    try:
        response = requests.post(
            token_endpoint,
            data=dict(form),
            headers={"Accept": "application/json"},
            timeout=HTTP_TIMEOUT_S,
        )
    except requests.RequestException as exc:
        raise AuthServerError(f"Could not reach the token endpoint: {exc}") from exc
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code != 200 or "access_token" not in body:
        error = body.get("error") if isinstance(body, dict) else None
        raise AuthServerError(error or f"HTTP {response.status_code}")
    return body


def _expiring(entry: Mapping[str, Any]) -> bool:
    return float(entry.get("expires_at") or 0) - time.time() < REFRESH_MARGIN_S


def refresh_session(api_url: str, stale_access_token: str | None = None) -> str:
    """Refresh the stored session and return a fresh access token.

    Refresh tokens rotate and reusing an old one revokes the whole family, so the refresh runs
    under the store lock and is skipped when another process already did it. With
    `stale_access_token` (after a 401) it refreshes unless the stored token already changed.
    """
    api_url = normalize_url(api_url)
    with store_lock():
        data = _read_all()
        entry = data.get(api_url)
        if not isinstance(entry, dict) or not entry.get("access_token"):
            raise NotSignedInError()
        if stale_access_token is not None:
            if entry["access_token"] != stale_access_token:
                return entry["access_token"]
        elif not _expiring(entry):
            return entry["access_token"]
        token_endpoint = entry.get("token_endpoint")
        # The refresh token only goes where login got it, on the instance's own origin.
        if not entry.get("refresh_token") or not token_endpoint:
            raise NotSignedInError()
        if not same_origin(token_endpoint, api_url):
            raise NotSignedInError()
        try:
            body = token_request(
                token_endpoint,
                {
                    "grant_type": GrantType.REFRESH_TOKEN.value,
                    "refresh_token": entry["refresh_token"],
                    "client_id": entry["client_id"],
                },
            )
        except AuthServerError as exc:
            if str(exc) in ("invalid_grant", "invalid_client"):
                data.pop(api_url, None)
                _write_all(data)
                raise NotSignedInError() from exc
            raise
        data[api_url] = entry_from_token_response(body, entry["client_id"], entry)
        _write_all(data)
        return data[api_url]["access_token"]


def session_token(api_url: str) -> str | None:
    """A usable access token from the stored session, refreshed when nearly expired."""
    entry = get_entry(api_url)
    if not entry or not entry.get("access_token"):
        return None
    if not _expiring(entry):
        return entry["access_token"]
    try:
        return refresh_session(api_url)
    except NotSignedInError:
        return None


def key_instance() -> str:
    """The instance an environment `RHESIS_API_KEY` belongs to: `RHESIS_BASE_URL`, else cloud."""
    return normalize_url(os.environ.get(ENV_BASE_URL) or CLOUD_API_URL)


def api_key(api_url: str) -> str | None:
    """`RHESIS_API_KEY` from the process environment, when it belongs to *api_url*.

    A `.env` in the working folder may come with a cloned repo, so it is never read, and the
    key never goes to another instance, not even one on this machine.
    """
    key = os.environ.get(ENV_API_KEY) or None
    return key if key and normalize_url(api_url) == key_instance() else None


def key_elsewhere(api_url: str) -> str | None:
    """The instance `RHESIS_API_KEY` belongs to, when it is set but not for *api_url*."""
    if os.environ.get(ENV_API_KEY) and api_key(api_url) is None:
        return key_instance()
    return None


def resolve_auth(api_url: str) -> Auth | None:
    """The credentials for *api_url*; raises UntrustedInstanceError rather than send them
    to an instance the developer never confirmed."""
    if not instance_trusted(api_url):
        if os.environ.get(ENV_API_KEY) or get_entry(api_url):
            raise UntrustedInstanceError(normalize_url(api_url))
        return None
    key = api_key(api_url)
    if key:
        return Auth(AuthKind.API_KEY, key)
    token = session_token(api_url)
    return Auth(AuthKind.SESSION, token) if token else None
