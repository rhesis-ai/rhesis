"""
Streamable HTTP MCP Client Telemetry Example

Demonstrates tracing Model Context Protocol (MCP) tool discovery and calls
over Streamable HTTP using the official ``mcp`` Python client and Rhesis
``@observe`` decorators.

Prerequisites:
    1. Start the Rhesis backend (or set RHESIS_API_KEY / RHESIS_BASE_URL)
    2. Install the MCP extra:
       uv sync --extra mcp

Run with:
    uv run --extra mcp examples/telemetry/mcp_streamable_http_example.py \
        --url http://localhost:8000/mcp
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from rhesis.sdk import RhesisClient, observe

env_path = Path(__file__).parent / ".env"
if env_path.exists():
    load_dotenv(env_path)

RhesisClient.from_environment()


@observe.tool(name="mcp_call", tool_type="mcp")
async def call_tool(
    session: ClientSession,
    name: str,
    arguments: dict[str, Any],
) -> Any:
    """Invoke a single MCP tool inside an ``ai.tool.invoke`` span."""
    # Only call tools from MCP servers you trust.
    return await session.call_tool(name, arguments)


@observe.agent(name="mcp_client")
async def run(
    url: str,
    tool_name: str | None = None,
    tool_args: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Connect to a Streamable HTTP MCP server, list tools, and optionally call one."""
    async with streamable_http_client(url) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            tool_names = [tool.name for tool in listed.tools]
            print(f"Connected to {url} ({len(tool_names)} tools available)")
            for name in tool_names[:10]:
                print(f"  - {name}")

            result: dict[str, Any] = {"url": url, "tools": tool_names}
            if tool_name:
                response = await call_tool(session, tool_name, tool_args or {})
                result["call"] = {
                    "tool": tool_name,
                    "is_error": bool(getattr(response, "isError", False)),
                    "content": [
                        getattr(item, "text", str(item)) for item in response.content
                    ],
                }
                print(json.dumps(result["call"], indent=2))
            return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Trace Streamable HTTP MCP tool calls with Rhesis."
    )
    parser.add_argument(
        "--url",
        default=os.getenv("MCP_SERVER_URL", "http://localhost:8000/mcp"),
        help="Streamable HTTP MCP server URL (default: $MCP_SERVER_URL or http://localhost:8000/mcp).",
    )
    parser.add_argument(
        "--tool",
        default=None,
        help="Optional MCP tool name to invoke after listing tools.",
    )
    parser.add_argument(
        "--args",
        default="{}",
        help='JSON object of arguments for --tool (default: "{}").',
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    tool_args = json.loads(args.args)
    if not isinstance(tool_args, dict):
        raise ValueError("--args must decode to a JSON object")
    asyncio.run(run(url=args.url, tool_name=args.tool, tool_args=tool_args))


if __name__ == "__main__":
    main()
