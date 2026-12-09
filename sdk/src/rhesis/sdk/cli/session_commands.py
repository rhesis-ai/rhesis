"""`rhesis session start|show|update|log`: the dev session routes."""

from __future__ import annotations

import argparse
import json
import subprocess
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from rhesis.sdk.cli.common import (
    SESSION_HEADER,
    Api,
    CliError,
    api_parent,
    output,
    session_parent,
)
from rhesis.sdk.repo_settings import SettingKey, ensure_checkout_id, find_repo_root, update_local


class ApprovalMode(str, Enum):
    PLAN = "plan"
    EACH_CREATE = "each_create"
    EACH_RUN = "each_run"


class SessionStatus(str, Enum):
    KEPT = "kept"
    DISCARDED = "discarded"


class EventKind(str, Enum):
    READ = "read"
    CHANGE = "change"
    NOTE = "note"
    APPROVAL = "approval"


def _values(enum: type[Enum]) -> list[str]:
    return [member.value for member in enum]


def strip_credentials(remote: str) -> str:
    """Drop user info from a URL remote. scp-style `git@host:org/repo` has no secret to drop."""
    parts = urlsplit(remote)
    if not parts.scheme or "@" not in parts.netloc:
        return remote
    host = parts.netloc.rsplit("@", 1)[1]
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


def repo_info(cwd: Path | None = None) -> dict[str, Any]:
    cwd = cwd or Path.cwd()
    root = find_repo_root(cwd)
    remote_url = None
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True
        )
        if top.returncode == 0:
            root = Path(top.stdout.strip())
        remote = subprocess.run(
            ["git", "config", "--get", "remote.origin.url"],
            cwd=cwd,
            capture_output=True,
            text=True,
        )
        if remote.returncode == 0 and remote.stdout.strip():
            remote_url = strip_credentials(remote.stdout.strip())
    except OSError:
        pass
    return {"name": root.name, "remote_url": remote_url}


def _session_id(api: Api, given: str | None) -> str:
    session_id = given or api.settings.session_id
    if not session_id:
        raise CliError("No session given and none stored.", 'Run `rhesis session start "..."`.')
    return session_id


def cmd_start(args: argparse.Namespace) -> None:
    api = Api()
    repo = {**repo_info(), "checkout_id": ensure_checkout_id(Path(api.settings.repo_root))}
    body: dict[str, Any] = {"request": args.request, "repo": repo}
    optional = {
        "title": args.title,
        "budget_usd": args.budget,
        "approval_mode": args.approval_mode,
        "project_id": args.project_id or api.settings.project_id,
    }
    body.update({k: v for k, v in optional.items() if v is not None})
    result = api.request("POST", "/dev_sessions", body)
    project = result.get("project") or {}
    update_local(
        Path(api.settings.repo_root),
        {
            SettingKey.SESSION_ID: result.get("session_id"),
            SettingKey.PROJECT_ID: project.get("id"),
            SettingKey.PROJECT_NAME: project.get("name"),
        },
    )
    instance = result.get("instance") or {}
    problems = instance.get("problems") or []
    created = " (new)" if project.get("created") else ""
    lines = [
        f"Session: {result.get('session_id')}",
        f"Project: {project.get('name')}{created}",
        f"Open: {result.get('url')}",
    ]
    if instance and not instance.get("model_ready", True):
        lines.append(f"Models are not ready on this {instance.get('kind', '')} instance.")
    for problem in problems:
        if isinstance(problem, dict):
            lines.append(f"Problem: {problem.get('message') or problem.get('code')}")
            if problem.get("fix"):
                lines.append(f"Fix: {problem['fix']}")
    output(args, result, *lines)


def cmd_show(args: argparse.Namespace) -> None:
    api = Api()
    session_id = _session_id(api, args.id or args.session)
    result = api.request("GET", f"/dev_sessions/{session_id}", headers={SESSION_HEADER: session_id})
    output(
        args,
        result,
        f"Session: {result.get('session_id') or result.get('id') or session_id}",
        f"Title: {result['title']}" if result.get("title") else None,
        f"Status: {result['status']}" if result.get("status") else None,
        f"Budget: {result['budget_usd']} USD" if result.get("budget_usd") is not None else None,
        f"Open: {result['url']}" if result.get("url") else None,
    )


def cmd_update(args: argparse.Namespace) -> None:
    api = Api()
    session_id = _session_id(api, args.id or args.session)
    body: dict[str, Any] = {}
    if args.plan_file:
        try:
            body["plan"] = json.loads(Path(args.plan_file).read_text())
        except (OSError, ValueError) as exc:
            raise CliError(f"Could not read the plan: {exc}", "Pass a JSON file.") from exc
    optional = {
        "budget_usd": args.budget,
        "status": args.status,
        "title": args.title,
        "approval_mode": args.approval_mode,
        "approved": True if args.approved else None,
    }
    body.update({k: v for k, v in optional.items() if v is not None})
    if not body:
        raise CliError("Nothing to update.", "Pass --budget, --status, --title, --plan-file ...")
    result = api.request(
        "PATCH", f"/dev_sessions/{session_id}", body, headers={SESSION_HEADER: session_id}
    )
    approval = (result or {}).get("approval") or {}
    output(
        args,
        result,
        f"Updated session {session_id}: {', '.join(body)}.",
        approval.get("next_step"),
    )


def _read_file(entry: str) -> dict[str, str]:
    """``path=why`` from ``--file``, where the reason is optional."""
    path, _, why = entry.partition("=")
    return {"path": path, "why": why} if why else {"path": path}


def _event_data(args: argparse.Namespace) -> dict[str, Any]:
    kind = EventKind(args.kind)
    if kind == EventKind.READ:
        data: dict[str, Any] = {"files": [_read_file(entry) for entry in args.file]}
        if args.summary:
            data["summary"] = args.summary
        return data
    if kind == EventKind.CHANGE:
        return {"files": list(args.file), "summary": args.summary, "sha": args.sha}
    if kind == EventKind.NOTE:
        if not args.text:
            raise CliError(
                "A note needs --text.", 'Run `rhesis session log --kind note --text "..."`.'
            )
        return {"text": args.text}
    data = {"approved": args.text or "plan and budget"}
    if args.budget is not None:
        data["budget_usd"] = args.budget
    return data


def cmd_log(args: argparse.Namespace) -> None:
    api = Api()
    session_id = _session_id(api, args.id or args.session)
    body = {"kind": args.kind, "data": _event_data(args)}
    result = api.request(
        "POST", f"/dev_sessions/{session_id}/events", body, headers={SESSION_HEADER: session_id}
    )
    output(args, result, f"Logged {args.kind} event {result.get('event_id', '')}".rstrip() + ".")


def register(sub: argparse._SubParsersAction) -> None:
    session = sub.add_parser("session", help="start and follow a dev session")
    commands = session.add_subparsers(dest="session_command", required=True)
    parents = [api_parent(), session_parent()]

    p = commands.add_parser("start", parents=[api_parent()], help="start a session")
    p.add_argument("request", help="what the developer asked for, in their words")
    p.add_argument("--title")
    p.add_argument("--budget", type=float, help="budget in USD")
    p.add_argument("--approval-mode", choices=_values(ApprovalMode))
    p.add_argument("--project-id")
    p.set_defaults(func=cmd_start)

    p = commands.add_parser("show", parents=parents, help="show a session")
    p.add_argument("id", nargs="?")
    p.set_defaults(func=cmd_show)

    p = commands.add_parser("update", parents=parents, help="change a session")
    p.add_argument("id", nargs="?")
    p.add_argument("--budget", type=float, help="budget in USD")
    p.add_argument("--status", choices=_values(SessionStatus))
    p.add_argument("--title")
    p.add_argument("--approval-mode", choices=_values(ApprovalMode))
    p.add_argument("--plan-file", help="a JSON file with the plan")
    p.add_argument(
        "--approved",
        action="store_true",
        help="propose this plan and budget; the developer approves on the session page",
    )
    p.set_defaults(func=cmd_update)

    p = commands.add_parser("log", parents=parents, help="add an event to a session")
    p.add_argument("id", nargs="?")
    p.add_argument("--kind", required=True, choices=_values(EventKind))
    p.add_argument(
        "--file",
        action="append",
        default=[],
        help="a file read or changed; for read, PATH=WHY gives the reason",
    )
    p.add_argument("--sha", help="the commit holding the change, once there is one")
    p.add_argument("--summary")
    p.add_argument("--text")
    p.add_argument("--budget", type=float, help="approved budget in USD (approval only)")
    p.set_defaults(func=cmd_log)
