"""The credentials store, auth order and refresh under the store lock."""

import os
import stat
import subprocess
import sys
import threading
import time

import pytest

from rhesis.sdk import credentials
from tests.sdk.cli.conftest import Reply, add_oauth_routes, store_session


def test_file_mode_and_atomic_write(api):
    store_session(api.url)
    path = credentials.credentials_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")] == []
    assert credentials.get_entry(api.url + "/")["access_token"] == "at-1"


def test_xdg_config_home_is_honoured(tmp_path):
    assert credentials.credentials_path() == tmp_path / "config" / "rhesis" / "credentials.json"


def test_api_key_wins_over_session(api, monkeypatch, repo):
    store_session(api.url)
    assert credentials.resolve_auth(api.url).kind == credentials.AuthKind.SESSION
    # A key in the folder's .env may come with a cloned repo: it never wins over sign-in.
    (repo / ".env").write_text("RHESIS_API_KEY=rh-dotenv\n")
    assert credentials.resolve_auth(api.url).kind == credentials.AuthKind.SESSION
    monkeypatch.setenv("RHESIS_API_KEY", "rh-env")
    assert credentials.resolve_auth(api.url).token == "rh-env"


def test_no_credentials(api):
    assert credentials.resolve_auth(api.url) is None


class RotatingTokenServer:
    """Token endpoint that rotates refresh tokens and revokes the family on reuse."""

    def __init__(self, api, delay_s: float = 0.0):
        self.valid = {"rt-1"}
        self.used: set[str] = set()
        self.revoked = False
        self.counter = 0
        self.delay_s = delay_s
        self.lock = threading.Lock()
        add_oauth_routes(api)
        api.route("POST", "/oauth/token", self.handle)

    def handle(self, request):
        time.sleep(self.delay_s)
        form = request.form
        assert form["grant_type"] == "refresh_token"
        assert form["client_id"].endswith("/oauth/clients/cli.json")
        with self.lock:
            token = form["refresh_token"]
            if token in self.used:
                self.revoked = True
                self.valid.clear()
            if self.revoked or token not in self.valid:
                return Reply(400, {"error": "invalid_grant"})
            self.valid.discard(token)
            self.used.add(token)
            self.counter += 1
            new_refresh = f"rt-{self.counter + 1}"
            self.valid.add(new_refresh)
        return Reply(
            body={
                "access_token": f"at-{self.counter + 1}",
                "token_type": "Bearer",
                "expires_in": 900,
                "refresh_token": new_refresh,
                "scope": "full",
            }
        )


def test_refresh_when_nearly_expired(api):
    server = RotatingTokenServer(api)
    store_session(api.url, ttl=30)
    assert credentials.session_token(api.url) == "at-2"
    entry = credentials.get_entry(api.url)
    assert entry["refresh_token"] == "rt-2"
    assert entry["email"] == "dev@example.com"
    assert entry["expires_at"] > time.time() + 800
    assert server.counter == 1
    # Fresh now, so no second refresh.
    assert credentials.session_token(api.url) == "at-2"
    assert server.counter == 1


def test_concurrent_refreshers_refresh_once(api):
    server = RotatingTokenServer(api, delay_s=0.3)
    store_session(api.url, ttl=0)
    results: list[str] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        try:
            results.append(credentials.refresh_session(api.url))
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert server.counter == 1
    assert server.revoked is False
    assert results == ["at-2"] * 4
    assert credentials.get_entry(api.url)["refresh_token"] == "rt-2"


def test_concurrent_401_retries_refresh_once(api):
    server = RotatingTokenServer(api, delay_s=0.2)
    store_session(api.url)  # not expiring: the 401 path forces the refresh
    barrier = threading.Barrier(2)
    results: list[str] = []

    def worker():
        barrier.wait()
        results.append(credentials.refresh_session(api.url, stale_access_token="at-1"))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert server.counter == 1
    assert results == ["at-2", "at-2"]


def test_invalid_grant_signs_out(api):
    server = RotatingTokenServer(api)
    server.valid.clear()
    store_session(api.url, ttl=0)
    with pytest.raises(credentials.NotSignedInError):
        credentials.refresh_session(api.url)
    assert credentials.get_entry(api.url) is None
    assert credentials.session_token(api.url) is None


def test_two_processes_refresh_once(api):
    """The CLI and `rhesis mcp` are separate processes; the file lock must hold across them."""
    server = RotatingTokenServer(api, delay_s=1.0)
    store_session(api.url, ttl=0)
    code = (
        "import sys\n"
        "from rhesis.sdk import credentials\n"
        "sys.stdin.readline()\n"
        f"print(credentials.refresh_session({api.url!r}))\n"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", code],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=dict(os.environ),
        )
        for _ in range(2)
    ]
    # Release both together so their refreshes overlap.
    for p in procs:
        p.stdin.write("go\n")
        p.stdin.flush()
    outputs = [p.communicate(timeout=60)[0].strip() for p in procs]
    assert [p.returncode for p in procs] == [0, 0]
    assert outputs == ["at-2", "at-2"]
    assert server.counter == 1
    assert server.revoked is False


def test_same_issuer_treats_loopback_spellings_as_one_server():
    from rhesis.sdk.credentials import same_issuer

    assert same_issuer("http://localhost:8080", "http://127.0.0.1:8080/")
    assert same_issuer("https://api.rhesis.ai", "https://api.rhesis.ai/")
    assert not same_issuer("http://localhost:8080", "http://127.0.0.1:8081")
    assert not same_issuer("http://localhost:8080", "http://evil.example:8080")
    assert not same_issuer("https://api.rhesis.ai", "https://api.rhesis.ai.evil.example")
