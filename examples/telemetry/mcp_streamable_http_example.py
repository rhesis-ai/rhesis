"""Remote Streamable HTTP MCP Client Telemetry Example.

Demonstrates manual Rhesis OpenTelemetry instrumentation for a Model Context Protocol
(MCP) Streamable HTTP client (JSON-RPC 2.0 over HTTP with ``MCP-Protocol-Version``
and ``Mcp-Session-Id`` headers):
  - Agent workflow boundary via ``@observe(span_name=AIOperationType.AGENT_INVOKE)``
  - Discovery span via ``@observe(span_name=AIOperationType.RETRIEVAL)`` (``tools/list``)
  - Read-only tool execution spans via ``@observe(span_name=AIOperationType.TOOL_INVOKE)``

Security note:
    Only connect to trusted MCP servers and enforce an explicit read-only tool
    allowlist before exposing remote tool calls to an autonomous agent.

Prerequisites:
    1. Start the Rhesis backend (optional for ``--mock`` local smoke test)
    2. Set ``RHESIS_API_KEY`` in ``examples/telemetry/.env``

Run offline (built-in local mock MCP server, no network required):
    python3 examples/telemetry/mcp_streamable_http_example.py --mock

Run against a local MCP server (default http://localhost:8000/mcp):
    uv run examples/telemetry/mcp_streamable_http_example.py

Run against a live public read-only MCP endpoint (e.g. Battle Training):
    uv run examples/telemetry/mcp_streamable_http_example.py \
        --url https://api.battle.training/mcp \
        --tool get_ladder \
        --args '{"ladder_id": "s3-standard"}'
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, TypeVar

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional in bare stdlib environments

    def load_dotenv(*_args: Any, **_kwargs: Any) -> bool:
        return False


F = TypeVar("F", bound=Callable[..., Any])

try:
    from rhesis.sdk import RhesisClient, observe
    from rhesis.telemetry.schemas import AIOperationType

    RHESIS_AVAILABLE = True
except ImportError:  # pragma: no cover - allows offline unit testing without full SDK
    RHESIS_AVAILABLE = False

    class AIOperationType:  # type: ignore[no-redef]
        AGENT_INVOKE = "ai.agent.invoke"
        RETRIEVAL = "ai.retrieval"
        TOOL_INVOKE = "ai.tool.invoke"

    class RhesisClient:  # type: ignore[no-redef]
        @classmethod
        def from_environment(cls) -> RhesisClient:
            return cls()

    def observe(**_kwargs: Any) -> Callable[[F], F]:  # type: ignore[no-redef]
        def _decorator(fn: F) -> F:
            return fn

        return _decorator


DEFAULT_MCP_URL = "http://localhost:8000/mcp"
MCP_PROTOCOL_VERSION = "2025-03-26"
DEFAULT_READ_ONLY_TOOLS = frozenset(
    {
        "get_ladder",
        "list_ladders",
        "list_matches",
        "get_match",
        "list_bots",
        "get_bot",
        "get_season",
        "ping",
    }
)


def parse_mcp_response(raw_body: bytes, content_type: str) -> dict[str, Any]:
    """Parse either application/json or text/event-stream MCP JSON-RPC responses."""
    text = raw_body.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    if "text/event-stream" in content_type.lower():
        data_lines: list[str] = []
        for line in text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload and payload != "[DONE]":
                    data_lines.append(payload)
        if not data_lines:
            raise ValueError("Empty SSE response from MCP server")
        return json.loads(data_lines[-1])
    return json.loads(text)


class StreamableHttpMcpClient:
    """Minimal stdlib Streamable HTTP MCP client with Rhesis telemetry spans."""

    def __init__(
        self,
        url: str,
        *,
        timeout: float = 15.0,
        allowed_tools: frozenset[str] | None = DEFAULT_READ_ONLY_TOOLS,
    ) -> None:
        self.url = url
        self.timeout = timeout
        self.allowed_tools = allowed_tools
        self.session_id: str | None = None
        self._req_id = 0

    def _post(self, payload: dict[str, Any], *, expect_response: bool = True) -> dict[str, Any]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
            "User-Agent": "rhesis-telemetry-mcp-example/1.0",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            if sid:
                self.session_id = sid
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            if not expect_response or not raw.strip():
                return {}
            return parse_mcp_response(raw, ctype)

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    @observe(span_name=AIOperationType.RETRIEVAL, mcp_method="initialize")
    def initialize(self) -> dict[str, Any]:
        """Run the MCP initialize handshake followed by notifications/initialized."""
        result = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "initialize",
                "params": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "rhesis-telemetry-example", "version": "1.0.0"},
                },
            }
        )
        if "error" in result:
            raise RuntimeError(f"MCP initialize failed: {result['error']}")
        # Complete the handshake with the standard initialized notification.
        self._post(
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            expect_response=False,
        )
        return result.get("result", {})

    @observe(span_name=AIOperationType.RETRIEVAL, mcp_method="tools/list")
    def list_tools(self) -> list[dict[str, Any]]:
        """Discover tools exposed by the remote MCP server."""
        result = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/list",
                "params": {},
            }
        )
        if "error" in result:
            raise RuntimeError(f"MCP tools/list failed: {result['error']}")
        tools = result.get("result", {}).get("tools", [])
        return tools if isinstance(tools, list) else []

    @observe(span_name=AIOperationType.TOOL_INVOKE, mcp_method="tools/call")
    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Invoke an allowlisted read-only MCP tool and validate isError."""
        if self.allowed_tools is not None and name not in self.allowed_tools:
            raise PermissionError(
                f"Tool {name!r} is not in the read-only allowlist: {sorted(self.allowed_tools)}"
            )
        result = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
        )
        if "error" in result:
            raise RuntimeError(f"MCP tools/call failed: {result['error']}")
        payload = result.get("result", {})
        if isinstance(payload, dict) and payload.get("isError"):
            raise RuntimeError(f"MCP tool {name!r} returned isError=true: {payload}")
        return payload


@observe(span_name=AIOperationType.AGENT_INVOKE, integration="mcp-streamable-http")
def run_traced_mcp_session(
    url: str,
    *,
    tool_name: str | None = None,
    tool_args: dict[str, Any] | None = None,
    allowed_tools: frozenset[str] | None = DEFAULT_READ_ONLY_TOOLS,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Run a full traced MCP session: initialize -> tools/list -> optional tools/call."""
    client = StreamableHttpMcpClient(url, timeout=timeout, allowed_tools=allowed_tools)
    init_info = client.initialize()
    tools = client.list_tools()
    tool_names = [t.get("name", "") for t in tools if isinstance(t, dict)]

    tool_result: dict[str, Any] | None = None
    if tool_name:
        tool_result = client.call_tool(tool_name, tool_args or {})

    return {
        "server": init_info.get("serverInfo", {}),
        "protocol_version": init_info.get("protocolVersion", MCP_PROTOCOL_VERSION),
        "session_id": client.session_id,
        "tool_count": len(tool_names),
        "tools_sample": tool_names[:10],
        "tool_result": tool_result,
    }


def start_mock_mcp_server() -> tuple[ThreadingHTTPServer, str]:
    """Start a local offline Streamable HTTP MCP server for smoke testing."""

    class _MockMcpHandler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            method = req.get("method")
            req_id = req.get("id")

            if method == "notifications/initialized":
                self.send_response(202)
                self.send_header("Mcp-Session-Id", "mock-session-001")
                self.end_headers()
                return

            if method == "initialize":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": MCP_PROTOCOL_VERSION,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock-mcp-server", "version": "1.0.0"},
                    },
                }
            elif method == "tools/list":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": [
                            {"name": "get_ladder", "description": "Read-only ladder snapshot"},
                            {"name": "ping", "description": "Health check"},
                        ]
                    },
                }
            elif method == "tools/call":
                params = req.get("params", {})
                name = params.get("name")
                if name == "get_ladder":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "isError": False,
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(
                                        {
                                            "ladder_id": params.get("arguments", {}).get(
                                                "ladder_id", "s3-standard"
                                            ),
                                            "entries": [{"bot": "sample-bot", "rating": 1200}],
                                        }
                                    ),
                                }
                            ],
                        },
                    }
                else:
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"isError": False, "content": [{"type": "text", "text": "pong"}]},
                    }
            else:
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown method: {method}"},
                }

            encoded = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", "mock-session-001")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockMcpHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}/mcp"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rhesis telemetry example for Streamable HTTP MCP")
    parser.add_argument(
        "--url",
        default=os.environ.get("MCP_SERVER_URL", DEFAULT_MCP_URL),
        help=(
            f"Streamable HTTP MCP endpoint URL (default: {DEFAULT_MCP_URL}; "
            "live public example: https://api.battle.training/mcp)"
        ),
    )
    parser.add_argument("--tool", default=None, help="Optional allowlisted read-only tool to call")
    parser.add_argument("--args", default="{}", help="JSON object of arguments for --tool")
    parser.add_argument("--timeout", type=float, default=15.0, help="HTTP timeout in seconds")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run against a built-in local mock MCP server (offline)",
    )
    args = parser.parse_args(argv)

    env_path = Path(__file__).parent / ".env"
    if env_path.exists():
        load_dotenv(env_path)

    if RHESIS_AVAILABLE and os.environ.get("RHESIS_API_KEY"):
        RhesisClient.from_environment()

    tool_args = json.loads(args.args)
    if not isinstance(tool_args, dict):
        raise ValueError("--args must decode to a JSON object")

    server: ThreadingHTTPServer | None = None
    target_url = args.url
    tool_name = args.tool
    if args.mock:
        server, target_url = start_mock_mcp_server()
        tool_name = tool_name or "get_ladder"

    try:
        summary = run_traced_mcp_session(
            target_url,
            tool_name=tool_name,
            tool_args=tool_args,
            timeout=args.timeout,
        )
    except (urllib.error.URLError, RuntimeError, PermissionError) as exc:
        print(f"MCP telemetry run failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
