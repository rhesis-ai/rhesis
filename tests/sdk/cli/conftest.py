"""Fixtures for the `rhesis` CLI tests: an isolated repo and config dir, and a fake Rhesis API."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import pytest

from rhesis.sdk import credentials


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]
    body: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.body) if self.body else None

    @property
    def form(self) -> dict[str, str]:
        return {k: v[0] for k, v in parse_qs(self.body.decode()).items()}


@dataclass
class Reply:
    status: int = 200
    body: Any = None
    headers: dict[str, str] = field(default_factory=dict)
    raw: bytes | None = None


Handler = Callable[[Request], Reply]


class FakeApi:
    """A real HTTP server on 127.0.0.1 with routes per (method, path)."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Handler] = {}
        self.requests: list[Request] = []
        self.lock = threading.Lock()
        api = self

        class _Handler(BaseHTTPRequestHandler):
            def _serve(self) -> None:
                parts = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                request = Request(
                    method=self.command,
                    path=parts.path,
                    query={k: v[0] for k, v in parse_qs(parts.query).items()},
                    headers={k.lower(): v for k, v in self.headers.items()},
                    body=self.rfile.read(length) if length else b"",
                )
                with api.lock:
                    api.requests.append(request)
                handler = api.routes.get((self.command, parts.path))
                reply = handler(request) if handler else Reply(404, {"detail": "Not Found"})
                if reply.raw is not None:
                    payload = reply.raw
                elif reply.body is None:
                    payload = b""
                else:
                    payload = json.dumps(reply.body).encode()
                self.send_response(reply.status)
                headers = dict(reply.headers)
                if reply.body is not None and reply.raw is None:
                    headers.setdefault("Content-Type", "application/json")
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = do_PATCH = do_DELETE = _serve

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.thread.start()

    def route(self, method: str, path: str, handler: Handler | Reply) -> None:
        self.routes[(method, path)] = handler if callable(handler) else (lambda _r: handler)

    def calls(self, method: str, path: str) -> list[Request]:
        return [r for r in self.requests if r.method == method and r.path == path]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def cli_env(set_api_keys, monkeypatch, tmp_path):
    """Run every test in a fresh git repo with its own config dir and no Rhesis env vars."""
    for name in ("RHESIS_API_KEY", "RHESIS_BASE_URL", "RHESIS_PROJECT_ID", "RHESIS_MCP_URL"):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    repo = tmp_path / "support-agent"
    repo.mkdir()
    git(repo, "init", "-q")
    monkeypatch.chdir(repo)
    return repo


@pytest.fixture
def repo(cli_env) -> Path:
    return cli_env


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi()
    monkeypatch.setenv("RHESIS_BASE_URL", fake.url)
    yield fake
    fake.close()


@pytest.fixture
def api_key(monkeypatch) -> str:
    monkeypatch.setenv("RHESIS_API_KEY", "rh-test-key")
    return "rh-test-key"


def store_session(api_url: str, access: str = "at-1", refresh: str = "rt-1", ttl: int = 900):
    credentials.save_entry(
        api_url,
        {
            "access_token": access,
            "refresh_token": refresh,
            "expires_at": int(time.time()) + ttl,
            "client_id": f"{api_url}/oauth/clients/cli.json",
            "token_endpoint": f"{api_url}/oauth/token",
            "revocation_endpoint": f"{api_url}/oauth/revoke",
            "email": "dev@example.com",
        },
    )


def add_oauth_routes(api: FakeApi) -> None:
    api.route(
        "GET",
        "/.well-known/oauth-authorization-server",
        Reply(
            body={
                "issuer": api.url,
                "authorization_endpoint": f"{api.url}/authorize",
                "token_endpoint": f"{api.url}/oauth/token",
                "revocation_endpoint": f"{api.url}/oauth/revoke",
            }
        ),
    )
