"""`rhesis mcp`: a stdio MCP server that forwards each message to `<api_url>/mcp/`.

Settings and credentials are read per message, so switching instance or signing in needs no
restart. Only JSON-RPC goes to stdout; anything else goes to stderr.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from typing import Any, Callable, Iterable, TextIO

import requests

from rhesis.sdk import credentials
from rhesis.sdk.cli.common import LOCAL_FIRST, with_checkout_id
from rhesis.sdk.repo_settings import CLOUD_API_URL, RepoSettings, normalize_url, resolve

CONNECT_TIMEOUT_S = 10
READ_TIMEOUT_S = 600
PROTOCOL_HEADER = "MCP-Protocol-Version"
SIGN_IN_TOOL = "sign_in"
SIGN_IN_FIX = (
    "Rhesis is not signed in. Run `rhesis login` yourself: it opens the developer's browser for "
    f"one click. Then try again. Do not look for a key anywhere else. {LOCAL_FIRST}"
)
SIGN_IN_DESCRIPTION = (
    "Rhesis is not signed in, so its tools are not available yet. Run `rhesis login` "
    "yourself: it opens the developer's browser for one click. The tools appear after that. "
    f"{LOCAL_FIRST}"
)
#: Read by the plugin's MCP setup before `rhesis mcp`; nothing reads it now.
OLD_MCP_URL = "RHESIS_MCP_URL"
SERVER_ERROR = -32000
PARSE_ERROR = -32700


def leftover_mcp_url(settings: RepoSettings) -> str | None:
    """The instance an old `RHESIS_MCP_URL` named, when nothing else chose one, so the
    server would otherwise fall back to the cloud without a word."""
    old = os.environ.get(OLD_MCP_URL)
    if not old or settings.configured or settings.api_url != CLOUD_API_URL:
        return None
    base = normalize_url(old).removesuffix("/mcp")
    return None if base == CLOUD_API_URL else base


def leftover_fix(base_url: str) -> str:
    return (
        f"{OLD_MCP_URL} is set to {os.environ[OLD_MCP_URL]}, but Rhesis no longer reads it, so "
        "nothing was sent. Run /rhesis-update to move this setup over, or run "
        f"`rhesis init --local --url {base_url}` in this folder and remove {OLD_MCP_URL}."
    )


def _sign_in_tool(description: str) -> dict[str, Any]:
    return {
        "name": SIGN_IN_TOOL,
        "description": description,
        "inputSchema": {"type": "object", "properties": {}},
    }


def signed_out_answer(
    message: Any, fix: str = SIGN_IN_FIX, description: str = SIGN_IN_DESCRIPTION
) -> dict[str, Any] | None:
    """The answer to a message while there are no credentials; None for notifications."""
    if not isinstance(message, dict) or "id" not in message or "method" not in message:
        return None
    method = message["method"]
    params = message.get("params") or {}
    if method == "initialize":
        result: dict[str, Any] = {
            "protocolVersion": params.get("protocolVersion"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "Rhesis", "version": _version()},
        }
    elif method == "tools/list":
        result = {"tools": [_sign_in_tool(description)]}
    elif method == "tools/call":
        result = {"isError": True, "content": [{"type": "text", "text": fix}]}
    elif method == "ping":
        result = {}
    else:
        return _error(message["id"], SERVER_ERROR, fix)
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def _version() -> str:
    from rhesis.sdk import __version__

    return __version__


def _error(message_id: Any, code: int, text: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": text}}


def iter_sse_messages(lines: Iterable[str]) -> Iterable[Any]:
    """JSON payloads of the `data:` events in a text/event-stream body."""
    data: list[str] = []
    for line in lines:
        if line == "":
            if data:
                yield json.loads("\n".join(data))
                data = []
        elif line.startswith("data:"):
            value = line[5:]
            data.append(value[1:] if value.startswith(" ") else value)
    if data:
        yield json.loads("\n".join(data))


class McpProxy:
    def __init__(
        self,
        stdin: TextIO,
        stdout: TextIO,
        settings_loader: Callable[[], RepoSettings] = resolve,
    ):
        self.stdin = stdin
        self.stdout = stdout
        self.settings_loader = settings_loader
        self.write_lock = threading.Lock()
        self.protocol_version: str | None = None

    def write(self, message: Any) -> None:
        line = json.dumps(message, separators=(",", ":"))
        with self.write_lock:
            self.stdout.write(line + "\n")
            self.stdout.flush()

    def run(self) -> None:
        threads: list[threading.Thread] = []
        for raw in self.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                message = json.loads(raw)
            except ValueError:
                self.write(_error(None, PARSE_ERROR, "Parse error"))
                continue
            if isinstance(message, dict) and message.get("method") == "initialize":
                # In line, so later requests carry the negotiated protocol version.
                self.handle(message)
                continue
            thread = threading.Thread(target=self.handle, args=(message,), daemon=True)
            thread.start()
            threads.append(thread)
            threads = [t for t in threads if t.is_alive()]
        for thread in threads:
            thread.join()

    def handle(self, message: Any) -> None:
        message_id = message.get("id") if isinstance(message, dict) else None
        try:
            self._handle(message)
        except Exception as exc:  # one bad message must not stop the proxy
            print(f"rhesis mcp: {exc}", file=sys.stderr)
            if message_id is not None:
                self.write(_error(message_id, SERVER_ERROR, f"rhesis mcp failed: {exc}"))

    def _signed_out(
        self, message: Any, fix: str = SIGN_IN_FIX, description: str = SIGN_IN_DESCRIPTION
    ) -> None:
        answer = signed_out_answer(message, fix, description)
        if answer is not None:
            self.write(answer)

    def _handle(self, message: Any) -> None:
        settings = self.settings_loader()
        is_request = isinstance(message, dict) and "id" in message and "method" in message
        old_url = leftover_mcp_url(settings)
        if old_url:
            # Answered, not refused at start: a client shows a tool's text, not a dead server's log.
            fix = leftover_fix(old_url)
            self._signed_out(message, fix, fix)
            return
        try:
            auth = credentials.resolve_auth(settings.api_url)
        except credentials.AuthServerError as exc:
            if is_request:
                self.write(_error(message["id"], SERVER_ERROR, f"Could not refresh sign-in: {exc}"))
            return
        except credentials.UntrustedInstanceError as exc:
            self._signed_out(message, f"Tell the developer: {exc.fix}")
            return
        if auth is None:
            self._signed_out(message)
            return

        message = _with_checkout(message, settings)
        response = self._post(settings, auth, message)
        if response is None:
            if is_request:
                self.write(
                    _error(
                        message["id"],
                        SERVER_ERROR,
                        f"Could not reach Rhesis at {settings.api_url}. Check the instance is "
                        "running and `rhesis init --show` names the right URL.",
                    )
                )
            return
        if response.status_code == 401 and auth.kind == credentials.AuthKind.SESSION:
            try:
                token = credentials.refresh_session(settings.api_url, auth.token)
            except (credentials.NotSignedInError, credentials.AuthServerError):
                token = None
            if token is None:
                self._signed_out(message)
                return
            auth = credentials.Auth(credentials.AuthKind.SESSION, token)
            response = self._post(settings, auth, message)
            if response is None:
                return
        self._relay(message, response, is_request)

    def _post(
        self, settings: RepoSettings, auth: credentials.Auth, message: Any
    ) -> requests.Response | None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **auth.header,
        }
        if settings.project_id:
            headers["X-Project-Id"] = settings.project_id
        if self.protocol_version:
            headers[PROTOCOL_HEADER] = self.protocol_version
        try:
            return requests.post(
                f"{settings.api_url}/mcp/",
                data=json.dumps(message),
                headers=headers,
                timeout=(CONNECT_TIMEOUT_S, READ_TIMEOUT_S),
                stream=True,
            )
        except requests.RequestException as exc:
            print(f"rhesis mcp: {exc}", file=sys.stderr)
            return None

    def _relay(self, message: Any, response: requests.Response, is_request: bool) -> None:
        with response:
            content_type = response.headers.get("Content-Type", "")
            if response.status_code == 202:
                return
            if content_type.startswith("text/event-stream"):
                # Event streams are UTF-8; with no charset, requests would read them as Latin-1.
                response.encoding = "utf-8"
                lines = response.iter_lines(decode_unicode=True)
                for payload in iter_sse_messages(line or "" for line in lines):
                    self._emit(message, payload)
                return
            body = response.content
            if not body:
                return
            try:
                payload = json.loads(body)
            except ValueError:
                payload = None
            if _is_jsonrpc(payload):
                self._emit(message, payload)
            elif is_request:
                text = f"Rhesis answered HTTP {response.status_code}."
                if response.status_code == 401:
                    text += (
                        " Check RHESIS_API_KEY, or run `rhesis login`: it opens the developer's "
                        "browser for one click."
                    )
                self.write(_error(message["id"], SERVER_ERROR, text))

    def _emit(self, message: Any, payload: Any) -> None:
        if (
            isinstance(message, dict)
            and message.get("method") == "initialize"
            and isinstance(payload, dict)
        ):
            version = (payload.get("result") or {}).get("protocolVersion")
            self.protocol_version = version or self.protocol_version
        self.write(payload)


def _with_checkout(message: Any, settings: RepoSettings) -> Any:
    """A start_session call gets this checkout's id, which the client cannot know."""
    if not isinstance(message, dict) or message.get("method") != "tools/call":
        return message
    params = message.get("params") or {}
    arguments = with_checkout_id(
        params.get("name", ""), params.get("arguments"), settings.repo_root
    )
    if arguments is params.get("arguments"):
        return message
    return {**message, "params": {**params, "arguments": arguments}}


def _is_jsonrpc(payload: Any) -> bool:
    if isinstance(payload, list):
        return all(_is_jsonrpc(item) for item in payload) and bool(payload)
    return isinstance(payload, dict) and payload.get("jsonrpc") == "2.0"


def cmd_mcp(args: argparse.Namespace) -> None:
    out = sys.stdout
    # Stray prints from anywhere else must not corrupt the JSON-RPC stream.
    sys.stdout = sys.stderr
    McpProxy(sys.stdin, out).run()


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("mcp", help="run the Rhesis MCP server over stdio")
    p.set_defaults(func=cmd_mcp)
