"""Every generation request writes one usage log line."""

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from rhesis.polyphemus.main import app
from rhesis.polyphemus.utils.rate_limit import check_rate_limit
from rhesis.polyphemus.utils.usage import log_usage

ROUTER = "rhesis.polyphemus.routers.services"
MESSAGE = {"messages": [{"role": "user", "content": "secret prompt"}]}


def _response(input_tokens: int, output_tokens: int) -> dict:
    return {
        "choices": [
            {"message": {"role": "assistant", "content": "answer"}, "finish_reason": "stop"}
        ],
        "model": "polyphemus-default",
        "usage": {
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    }


def _usage_lines(caplog) -> list[dict]:
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("usage ")]
    return [dict(field.split("=", 1) for field in line.split()[1:]) for line in lines]


@pytest.fixture
def client(monkeypatch, caplog):
    monkeypatch.setenv("POLYPHEMUS_ENDPOINT_ID", "endpoint")
    monkeypatch.setenv("POLYPHEMUS_PROJECT_ID", "project")
    user = MagicMock(id="user-1", email="user@example.com")
    app.dependency_overrides[check_rate_limit] = lambda: user
    caplog.set_level(logging.INFO, logger="rhesis-polyphemus")
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _mock_generate(name: str, **kwargs):
    return patch(f"{ROUTER}.{name}", new=AsyncMock(**kwargs))


def test_single_request(client, caplog):
    with _mock_generate("generate_text_via_vertex_endpoint", return_value=_response(8, 12)):
        assert client.post("/generate", json=MESSAGE).status_code == 200

    (line,) = _usage_lines(caplog)
    assert int(line.pop("duration_ms")) >= 0
    assert line == {
        "endpoint": "generate",
        "user_id": "user-1",
        "status": "ok",
        "items": "1",
        "failed_items": "0",
        "input_tokens": "8",
        "output_tokens": "12",
    }


def test_batch_adds_up_tokens_and_counts_failed_items(client, caplog):
    results = [_response(8, 12), {"error": "timeout"}, _response(1, 2)]
    with _mock_generate("generate_text_batch_via_vertex_endpoint", return_value=results):
        resp = client.post("/generate_batch", json={"requests": [MESSAGE] * 3})
    assert resp.status_code == 200

    (line,) = _usage_lines(caplog)
    assert (line["endpoint"], line["status"]) == ("generate_batch", "ok")
    assert (line["items"], line["failed_items"]) == ("3", "1")
    assert (line["input_tokens"], line["output_tokens"]) == ("9", "14")


@pytest.mark.parametrize(
    "path, function, body, items",
    [
        ("/generate", "generate_text_via_vertex_endpoint", MESSAGE, "1"),
        (
            "/generate_batch",
            "generate_text_batch_via_vertex_endpoint",
            {"requests": [MESSAGE] * 2},
            "2",
        ),
    ],
)
def test_failed_request_is_logged(client, caplog, path, function, body, items):
    with _mock_generate(function, side_effect=RuntimeError("model is down")):
        assert client.post(path, json=body).status_code == 500

    (line,) = _usage_lines(caplog)
    assert line["status"] == "error"
    assert (line["items"], line["failed_items"]) == (items, items)
    assert (line["input_tokens"], line["output_tokens"]) == ("0", "0")


def test_cancelled_request_is_logged(caplog):
    caplog.set_level(logging.INFO, logger="rhesis-polyphemus")
    with pytest.raises(asyncio.CancelledError), log_usage("generate", "user-1"):
        raise asyncio.CancelledError

    (line,) = _usage_lines(caplog)
    assert line["status"] == "error"


def test_logs_hold_no_email_or_content(client, caplog):
    with _mock_generate("generate_text_via_vertex_endpoint", return_value=_response(8, 12)):
        client.post("/generate", json=MESSAGE)

    assert "user@example.com" not in caplog.text
    assert "secret prompt" not in caplog.text
