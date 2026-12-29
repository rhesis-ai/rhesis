"""The worker's health server reports status only, never configuration values."""

import importlib.util
import threading
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[3] / "apps" / "worker" / "health_server.py"
_VALUE = "sentinel-config-value"


@pytest.fixture
def health_url(monkeypatch):
    spec = importlib.util.spec_from_file_location("worker_health_server_under_test", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # Port 1 refuses at once, so the Redis checks fail without a broker.
    broker_url = f"redis://user:{_VALUE}@127.0.0.1:1/0"
    monkeypatch.setattr(module.HealthHandler, "_get_broker_url", lambda self: broker_url)
    monkeypatch.setattr(module.HealthHandler, "_get_result_backend", lambda self: broker_url)
    monkeypatch.setattr(module.HealthHandler, "_test_redis_connection", lambda self: "connected")
    monkeypatch.setenv("SOME_SETTING", _VALUE)

    server = HTTPServer(("127.0.0.1", 0), module.HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


@pytest.mark.parametrize("path", ["/health/basic", "/health", "/debug", "/debug/redis"])
def test_endpoint_returns_no_config_value(health_url, path):
    status, body = _get(health_url + path)

    assert status == 200
    assert _VALUE not in body


def test_environment_is_not_served(health_url):
    status, body = _get(health_url + "/debug/env")

    assert status == 404
    assert _VALUE not in body
