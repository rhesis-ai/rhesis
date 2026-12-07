"""`rhesis connect` (the agent's key from a one-use code) and `rhesis link-cloud`."""

from __future__ import annotations

import argparse
import os
import re
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from rhesis.sdk.cli.common import SESSION_HEADER, Api, CliError, api_parent, output
from rhesis.sdk.repo_settings import (
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_PROJECT_ID,
    InstanceKind,
    ensure_git_excluded,
    find_repo_root,
    is_git_ignored,
    is_git_repo,
)

FALLBACK_ENV_FILE = ".env.rhesis"
ENV_ENVIRONMENT = "RHESIS_ENVIRONMENT"
LOCAL_ENVIRONMENT = "local"
OTEL_ENDPOINT = "OTEL_EXPORTER_OTLP_ENDPOINT"
OTEL_PROTOCOL = "OTEL_EXPORTER_OTLP_PROTOCOL"
OTEL_HEADERS = "OTEL_EXPORTER_OTLP_HEADERS"
OTEL_RESOURCE = "OTEL_RESOURCE_ATTRIBUTES"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _quote(value: str) -> str:
    return value if re.fullmatch(r"[A-Za-z0-9_\-.:/@+=]*", value) else f'"{value}"'


def write_env_values(path: Path, values: dict[str, str]) -> None:
    """Set keys in an env file in place, keeping every other line."""
    lines = path.read_text().splitlines() if path.exists() else []
    pending = dict(values)
    for i, line in enumerate(lines):
        match = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if match and match.group(1) in pending:
            key = match.group(1)
            lines[i] = f"{key}={_quote(pending.pop(key))}"
    lines.extend(f"{key}={_quote(value)}" for key, value in pending.items())
    is_new = not path.exists()
    path.write_text("\n".join(lines) + "\n")
    if is_new:
        os.chmod(path, 0o600)


def choose_env_file(requested: Path) -> Path:
    """The requested file when git ignores it (or there is no repo), else `.env.rhesis`."""
    folder = requested.parent
    if not is_git_repo(folder) or is_git_ignored(requested):
        return requested
    fallback = folder / FALLBACK_ENV_FILE
    ensure_git_excluded(find_repo_root(folder), fallback)
    return fallback


def _new_code(otlp: bool) -> str:
    """Ask for a code as connect_agent does, so a signed-in shell needs no coding agent."""
    api = Api()
    headers = {SESSION_HEADER: api.settings.session_id} if api.settings.session_id else {}
    if api.settings.project_id:
        headers["X-Project-Id"] = api.settings.project_id
    path = "/connector/enrollments" + ("?runtime=other" if otlp else "")
    created = api.request("POST", path, headers=headers)
    return created["code"]


def otlp_values(base_url: str, api_key: str) -> dict[str, str]:
    """The OpenTelemetry exporter settings for an agent not written in Python."""
    return {
        OTEL_ENDPOINT: f"{base_url.rstrip('/')}/telemetry",
        OTEL_PROTOCOL: "http/protobuf",
        OTEL_HEADERS: f"Authorization=Bearer%20{api_key}",
        OTEL_RESOURCE: "deployment.environment=local",
    }


def cmd_connect(args: argparse.Namespace) -> None:
    code = args.code or _new_code(args.otlp)
    api = Api(require_auth=False)
    result = api.request("POST", "/connector/enrollments/redeem", {"code": code})
    if not isinstance(result, dict) or not result.get("api_key"):
        raise CliError("Rhesis did not return a key for this code.", "Ask for a new code.")
    requested = Path(args.env_file).resolve()
    target = choose_env_file(requested)
    values = {
        ENV_API_KEY: result["api_key"],
        ENV_BASE_URL: result.get("base_url") or api.settings.api_url,
    }
    if result.get("project_id"):
        values[ENV_PROJECT_ID] = result["project_id"]
    values[ENV_ENVIRONMENT] = LOCAL_ENVIRONMENT
    if args.otlp:
        values.update(otlp_values(values[ENV_BASE_URL], result["api_key"]))
    write_env_values(target, values)
    shown = os.path.relpath(target)
    # The key never goes to stdout, so it never reaches the coding agent's context.
    summary = {
        "env_file": shown,
        "keys": list(values),
        "base_url": values[ENV_BASE_URL],
        "project_id": result.get("project_id"),
        "project_name": result.get("project_name"),
    }
    note = None
    if target != requested:
        note = (
            f"{os.path.relpath(requested)} is not ignored by git, so the key went to {shown} "
            "instead. Load that file in your agent."
        )
    project = result.get("project_name") or result.get("project_id")
    output(
        args,
        summary,
        f"Wrote {', '.join(values)} to {shown}.",
        f"Project: {project}" if project else None,
        note,
    )


def _is_local(api: Api) -> bool:
    host = urlsplit(api.settings.api_url).hostname or ""
    return api.settings.instance == InstanceKind.LOCAL or host in LOOPBACK_HOSTS


def cmd_link_cloud(args: argparse.Namespace) -> None:
    api = Api()
    if not _is_local(api):
        raise CliError(
            "link-cloud gives a local instance access to your cloud models.",
            "Run `rhesis init --local` first.",
        )
    result = api.request("POST", "/platform/cloud_link/start")
    url = result.get("authorize_url") if isinstance(result, dict) else None
    if not url:
        raise CliError("The instance did not return a sign-in link.")
    if not args.no_browser:
        webbrowser.open(url)
    output(args, result, "Open this link to sign in to Rhesis cloud:", url)


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("connect", parents=[api_parent()], help="write your agent's key to .env")
    p.add_argument("--code", help="the code connect_agent gave you; omit to get one yourself")
    p.add_argument("--otlp", action="store_true", help="also write OpenTelemetry exporter settings")
    p.add_argument("--env-file", default=".env", help="env file to write (default .env)")
    p.set_defaults(func=cmd_connect)

    p = sub.add_parser(
        "link-cloud", parents=[api_parent()], help="let a local instance use your cloud models"
    )
    p.add_argument("--no-browser", action="store_true", help="only print the link")
    p.set_defaults(func=cmd_link_cloud)
