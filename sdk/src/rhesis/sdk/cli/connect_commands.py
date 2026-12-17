"""`rhesis connect` (the agent's key from a one-use code) and `rhesis link-cloud`."""

from __future__ import annotations

import argparse
import os
import re
import webbrowser
from pathlib import Path

from dotenv import dotenv_values

from rhesis.environments import checkout_environment
from rhesis.sdk import credentials
from rhesis.sdk.cli.common import (
    Api,
    CliError,
    api_parent,
    output,
    untrusted_error,
)
from rhesis.sdk.repo_settings import (
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_PROJECT_ID,
    InstanceKind,
    ensure_checkout_id,
    ensure_git_excluded,
    find_repo_root,
    is_git_ignored,
    is_git_repo,
    is_git_tracked,
)

FALLBACK_ENV_FILE = ".env.rhesis"
ENV_ENVIRONMENT = "RHESIS_ENVIRONMENT"
OTEL_ENDPOINT = "OTEL_EXPORTER_OTLP_ENDPOINT"
OTEL_PROTOCOL = "OTEL_EXPORTER_OTLP_PROTOCOL"
OTEL_HEADERS = "OTEL_EXPORTER_OTLP_HEADERS"
OTEL_RESOURCE = "OTEL_RESOURCE_ATTRIBUTES"


def _quote(value: str) -> str:
    return value if re.fullmatch(r"[A-Za-z0-9_\-.:/@+=]*", value) else f'"{value}"'


def write_env_values(path: Path, values: dict[str, str]) -> None:
    """Set keys in an env file in place, keeping every other line. A key set twice keeps one
    line, since dotenv reads the last one."""
    lines = path.read_text().splitlines() if path.exists() else []
    kept: list[str] = []
    written: set[str] = set()
    for line in lines:
        match = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        key = match.group(1) if match else None
        if key in values:
            if key not in written:
                kept.append(f"{key}={_quote(values[key])}")
                written.add(key)
            continue
        kept.append(line)
    kept.extend(f"{key}={_quote(value)}" for key, value in values.items() if key not in written)
    # Created 0600, so the key is never readable by others, even briefly. The mode only
    # applies to a new file, so an existing one is narrowed before the key goes in.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write("\n".join(kept) + "\n")


def choose_env_file(requested: Path) -> Path:
    """The requested file when git ignores it (or there is no repo), else `.env.rhesis`."""
    folder = requested.parent
    if not is_git_repo(folder) or is_git_ignored(requested):
        return requested
    fallback = folder / FALLBACK_ENV_FILE
    if is_git_tracked(fallback):
        # Ignoring a file does nothing once git tracks it: the key would be committed.
        raise CliError(
            f"{os.path.relpath(requested)} is not ignored by git and "
            f"{os.path.relpath(fallback)} is tracked by git, so the key was not written.",
            f"Add {requested.name} to .gitignore, or stop tracking {FALLBACK_ENV_FILE} "
            f"(`git rm --cached {FALLBACK_ENV_FILE}`), then run rhesis connect again.",
        )
    ensure_git_excluded(find_repo_root(folder), fallback)
    return fallback


def _new_enrollment(otlp: bool) -> dict:
    """Ask for a one-use code, so a signed-in shell needs nothing else. With ``otlp`` the
    answer also carries the bridge for an agent not written in Python."""
    api = Api()
    headers = {}
    if api.settings.project_id:
        headers["X-Project-Id"] = api.settings.project_id
    path = "/connector/enrollments" + ("?runtime=other" if otlp else "")
    return api.request("POST", path, headers=headers)


def write_bridge(folder: Path, bridge: dict | None) -> str | None:
    """Write the bridge file Rhesis calls for an agent not written in Python, unless one is
    there already; the line saying how to start it."""
    if not bridge or not bridge.get("file") or not bridge.get("code"):
        return None
    path = folder / bridge["file"]
    if not path.exists():
        path.write_text(bridge["code"])
    return f"Bridge: {os.path.relpath(path)}. Start it next to the agent with `{bridge['run']}`."


def otlp_values(base_url: str, api_key: str, environment: str) -> dict[str, str]:
    """The OpenTelemetry exporter settings for an agent not written in Python."""
    return {
        OTEL_ENDPOINT: f"{base_url.rstrip('/')}/telemetry",
        OTEL_PROTOCOL: "http/protobuf",
        OTEL_HEADERS: f"Authorization=Bearer%20{api_key}",
        OTEL_RESOURCE: f"deployment.environment={environment}",
    }


def _refuse_other_project(path: Path, project_id: str | None) -> None:
    """An env file that already connects another project belongs to something else (a
    service's own settings, another agent): writing over it would break that."""
    if not project_id or not path.is_file():
        return
    existing = dotenv_values(path).get(ENV_PROJECT_ID)
    if existing and existing != project_id:
        raise CliError(
            f"{os.path.relpath(path)} already connects another Rhesis project "
            f"({ENV_PROJECT_ID}={existing}), so it was left alone.",
            "Run rhesis connect with --env-file naming this agent's own file, and load that "
            "file in the agent.",
        )


def cmd_connect(args: argparse.Namespace) -> None:
    # Not resolve(): a .env linked from elsewhere is still this repo's file, and its path in
    # the repo is the one to check against git and to show.
    requested = Path(args.env_file).absolute()
    target = choose_env_file(requested)
    api = Api(require_auth=False)
    api_url = api.settings.api_url
    # The code is as good as a key: it only goes to an instance the developer confirmed.
    if not credentials.instance_trusted(api_url):
        raise untrusted_error(credentials.UntrustedInstanceError(api_url))
    # Checked before the code is spent, when the repository's project is known.
    _refuse_other_project(target, api.settings.project_id)
    enrollment = {} if args.code else _new_enrollment(args.otlp)
    code = args.code or enrollment["code"]
    result = api.request("POST", "/connector/enrollments/redeem", {"code": code})
    if not isinstance(result, dict) or not result.get("api_key"):
        raise CliError("Rhesis did not return a key for this code.", "Ask for a new code.")
    base_url = result.get("base_url") or api_url
    if not credentials.same_issuer(base_url, api_url):
        raise CliError(
            f"Rhesis at {api_url} answered with another address ({base_url}), so nothing "
            "was written.",
            "Check `rhesis init --show` names the instance you meant, then ask for a new code.",
        )
    _refuse_other_project(target, result.get("project_id"))
    values = {ENV_API_KEY: result["api_key"], ENV_BASE_URL: base_url}
    if result.get("project_id"):
        values[ENV_PROJECT_ID] = result["project_id"]
    # This checkout's own environment, so another checkout of the repo never answers its runs.
    environment = checkout_environment(ensure_checkout_id(Path(api.settings.repo_root)))
    values[ENV_ENVIRONMENT] = environment
    if args.otlp:
        values.update(otlp_values(values[ENV_BASE_URL], result["api_key"], environment))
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
    bridge = write_bridge(requested.parent, enrollment.get("bridge")) if args.otlp else None
    output(
        args,
        summary,
        f"Wrote {', '.join(values)} to {shown}.",
        f"Project: {project}" if project else None,
        note,
        bridge,
    )


def _is_local(api: Api) -> bool:
    return api.settings.instance == InstanceKind.LOCAL or credentials.is_loopback_url(
        api.settings.api_url
    )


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
    p.add_argument("--code", help="a one-use code from Rhesis; omit to get one yourself")
    p.add_argument("--otlp", action="store_true", help="also write OpenTelemetry exporter settings")
    p.add_argument("--env-file", default=".env", help="env file to write (default .env)")
    p.set_defaults(func=cmd_connect)

    p = sub.add_parser(
        "link-cloud", parents=[api_parent()], help="let a local instance use your cloud models"
    )
    p.add_argument("--no-browser", action="store_true", help="only print the link")
    p.set_defaults(func=cmd_link_cloud)
