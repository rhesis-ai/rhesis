"""`rhesis tool`: call any Rhesis MCP tool from a shell, for agents without MCP.

The answer is the tool's own text, the same an MCP client gets. The stored session is passed
as `session_id`, so what the call creates is grouped under it.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from rhesis.sdk.cli.common import (
    Api,
    CliError,
    error_from_response,
    session_parent,
    with_checkout_id,
)
from rhesis.sdk.cli.mcp_proxy import iter_sse_messages

# Tools that take no session: they are about projects or jobs, not one piece of work.
_NO_SESSION = frozenset({"list_projects", "get_project", "create_project", "get_job_status"})


def _arguments(args: argparse.Namespace, session_id: str | None) -> dict[str, Any]:
    try:
        arguments = json.loads(args.args) if args.args else {}
    except ValueError as exc:
        raise CliError(f"--args is not JSON: {exc}", "Pass a JSON object.") from exc
    if not isinstance(arguments, dict):
        raise CliError("--args must be a JSON object.", "Pass a JSON object.")
    if session_id and args.name not in _NO_SESSION:
        arguments.setdefault("session_id", session_id)
    return arguments


def _call(api: Api, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """One JSON-RPC request to the stateless MCP endpoint; its result."""
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = api._send("POST", f"{api.settings.api_url}/mcp/", message, headers)
    if response.status_code >= 400:
        raise error_from_response(response)
    if response.headers.get("Content-Type", "").startswith("text/event-stream"):
        # Event streams are UTF-8; with no charset, requests would read them as Latin-1.
        response.encoding = "utf-8"
        payloads = list(iter_sse_messages(response.text.splitlines()))
    else:
        payloads = [response.json()]
    answer = next((p for p in payloads if isinstance(p, dict) and p.get("id") == 1), None)
    if answer is None:
        raise CliError("Rhesis sent no answer to the tool call.")
    if "error" in answer:
        raise CliError(answer["error"].get("message", "The tool call failed."))
    return answer["result"]


def _describe(api: Api, name: str) -> int:
    """The tool's description and input schema, so a shell-only agent knows what to pass."""
    tools = {t["name"]: t for t in _call(api, "tools/list", {}).get("tools", [])}
    tool = tools.get(name)
    if tool is None:
        raise CliError(f"No tool named {name}.", "Run `rhesis tool` to list the tools.")
    print(tool.get("description", "").strip())
    print(json.dumps(tool.get("inputSchema", {}), indent=2))
    return 0


def cmd_tool(args: argparse.Namespace) -> int:
    api = Api()
    if args.name is None:
        tools = _call(api, "tools/list", {}).get("tools", [])
        for tool in sorted(tools, key=lambda t: t["name"]):
            print(tool["name"])
        return 0
    if args.describe:
        return _describe(api, args.name)
    session_id = args.session or api.settings.session_id
    result = _call(
        api,
        "tools/call",
        {
            "name": args.name,
            "arguments": with_checkout_id(
                args.name, _arguments(args, session_id), api.settings.repo_root
            ),
        },
    )
    text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("text"))
    print(text)
    return 1 if result.get("isError") else 0


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "tool",
        parents=[session_parent()],
        help="call any Rhesis MCP tool; without a name, list them",
    )
    p.add_argument("name", nargs="?", help="the tool's name, such as create_metric")
    p.add_argument("--args", help="the tool's arguments as a JSON object")
    p.add_argument(
        "--describe", action="store_true", help="print the tool's description and input schema"
    )
    p.set_defaults(func=cmd_tool)
