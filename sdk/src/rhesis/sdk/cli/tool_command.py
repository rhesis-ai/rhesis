"""`rhesis tool`: call any Rhesis MCP tool from a shell, for agents without MCP.

The answer is the tool's own text, the same an MCP client gets. The call says which checkout
and branch it is from, so what it creates is grouped with this branch's work.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from rhesis.sdk.cli.common import Api, CliError, error_from_response
from rhesis.sdk.cli.mcp_proxy import iter_sse_messages


def _arguments(args: argparse.Namespace) -> dict[str, Any]:
    try:
        arguments = json.loads(args.args) if args.args else {}
    except ValueError as exc:
        raise CliError(f"--args is not JSON: {exc}", "Pass a JSON object.") from exc
    if not isinstance(arguments, dict):
        raise CliError("--args must be a JSON object.", "Pass a JSON object.")
    return arguments


def _call(api: Api, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """One JSON-RPC request to the stateless MCP endpoint; its result."""
    headers = {
        **api.work_headers,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = api._send("POST", f"{api.settings.api_url}/mcp/", message, headers)
    if response.status_code >= 400:
        raise error_from_response(response)
    if response.headers.get("Content-Type", "").startswith("text/event-stream"):
        # Split the bytes: str.splitlines() also breaks at U+2028, which JSON leaves unescaped.
        # Event streams are UTF-8, whatever the charset.
        lines = (line.decode("utf-8", "replace") for line in response.content.splitlines())
        payloads = list(iter_sse_messages(lines))
    else:
        payloads = [response.json()]
    answer = next((p for p in payloads if isinstance(p, dict) and p.get("id") == 1), None)
    if answer is None:
        raise CliError("Rhesis sent no answer to the tool call.")
    error = answer.get("error")
    if error is not None:
        if isinstance(error, dict):
            message = error.get("message") or "The tool call failed."
        else:
            message = str(error) or "The tool call failed."
        raise CliError(message)
    result = answer.get("result")
    if not isinstance(result, dict):
        raise CliError("Rhesis sent an invalid answer to the tool call.")
    return result


def _list_tools(api: Api) -> list[dict[str, Any]]:
    """Fetch all tools across MCP `tools/list` pagination."""
    tools: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    cursor: str | None = None
    seen_cursors: set[str] = set()
    while True:
        params: dict[str, Any] = {"cursor": cursor} if cursor is not None else {}
        result = _call(api, "tools/list", params)
        raw_tools = result.get("tools")
        for tool in raw_tools if isinstance(raw_tools, list) else []:
            if not isinstance(tool, dict):
                continue
            name = tool.get("name")
            if not isinstance(name, str) or name in seen_names:
                continue
            seen_names.add(name)
            tools.append(tool)
        next_cursor = result.get("nextCursor")
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    return tools


def _describe(api: Api, name: str) -> int:
    """The tool's description and input schema, so a shell-only agent knows what to pass."""
    tools = {t["name"]: t for t in _list_tools(api) if isinstance(t.get("name"), str)}
    tool = tools.get(name)
    if tool is None:
        raise CliError(f"No tool named {name}.", "Run `rhesis tool` to list the tools.")
    print((tool.get("description") or "").strip())
    print(json.dumps(tool.get("inputSchema") or {}, indent=2))
    return 0


def cmd_tool(args: argparse.Namespace) -> int:
    api = Api()
    if args.name is None:
        tools = [t for t in _list_tools(api) if isinstance(t.get("name"), str)]
        for tool in sorted(tools, key=lambda t: t["name"]):
            print(tool["name"])
        return 0
    if args.describe:
        return _describe(api, args.name)
    result = _call(api, "tools/call", {"name": args.name, "arguments": _arguments(args)})
    content = result.get("content")
    text = "\n".join(
        c["text"]
        for c in (content if isinstance(content, list) else [])
        if isinstance(c, dict) and isinstance(c.get("text"), str) and c["text"]
    )
    print(text)
    return 1 if result.get("isError") else 0


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("tool", help="call any Rhesis MCP tool; without a name, list them")
    p.add_argument("name", nargs="?", help="the tool's name, such as create_metric")
    p.add_argument("--args", help="the tool's arguments as a JSON object")
    p.add_argument(
        "--describe", action="store_true", help="print the tool's description and input schema"
    )
    p.set_defaults(func=cmd_tool)
