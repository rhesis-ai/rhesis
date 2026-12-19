"""Offline unit tests for examples/telemetry/mcp_streamable_http_example.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest


def _load_example_module() -> ModuleType:
    module_path = Path(__file__).resolve().parent / "mcp_streamable_http_example.py"
    spec = importlib.util.spec_from_file_location("mcp_streamable_http_example", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load module from {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load_example_module()


def test_parse_mcp_response_json_and_sse() -> None:
    json_payload = b'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}'
    assert mod.parse_mcp_response(json_payload, "application/json") == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"ok": True},
    }

    sse_payload = (
        b"event: message\n"
        b'data: {"jsonrpc":"2.0","id":1,"result":{"step":1}}\n\n'
        b"event: message\n"
        b'data: {"jsonrpc":"2.0","id":1,"result":{"step":2}}\n\n'
    )
    assert mod.parse_mcp_response(sse_payload, "text/event-stream; charset=utf-8")["result"] == {
        "step": 2
    }


def test_traced_session_against_mock_server() -> None:
    server, url = mod.start_mock_mcp_server()
    try:
        summary = mod.run_traced_mcp_session(
            url,
            tool_name="get_ladder",
            tool_args={"ladder_id": "s3-standard"},
        )
    finally:
        server.shutdown()
        server.server_close()

    assert summary["server"]["name"] == "mock-mcp-server"
    assert summary["session_id"] == "mock-session-001"
    assert summary["tool_count"] == 2
    assert "get_ladder" in summary["tools_sample"]
    assert summary["tool_result"]["isError"] is False


def test_read_only_allowlist_blocks_unlisted_tool() -> None:
    server, url = mod.start_mock_mcp_server()
    try:
        client = mod.StreamableHttpMcpClient(url)
        client.initialize()
        with pytest.raises(PermissionError, match="not in the read-only allowlist"):
            client.call_tool("delete_everything", {})
    finally:
        server.shutdown()
        server.server_close()


def test_cli_mock_mode_exits_zero() -> None:
    script = Path(mod.__file__).resolve()
    proc = subprocess.run(
        [sys.executable, str(script), "--mock"],
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["tool_count"] == 2
    assert data["session_id"] == "mock-session-001"
