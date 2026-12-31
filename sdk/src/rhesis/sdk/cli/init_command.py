"""`rhesis init`: choose cloud or local for this repo and remember the project.

It also prints the branch this checkout's work is grouped by and the environment its agent
registers in."""

from __future__ import annotations

import argparse
from typing import Any

from rhesis.sdk import credentials
from rhesis.sdk.cli.common import CliError, output, print_json
from rhesis.sdk.cli.work import work_context, work_lines
from rhesis.sdk.repo_settings import (
    DEFAULT_API_URLS,
    InstanceKind,
    SettingKey,
    find_repo_root,
    normalize_url,
    read_local,
    resolve,
    update_local,
)


def cmd_init(args: argparse.Namespace) -> None:
    instance = InstanceKind.CLOUD if args.cloud else InstanceKind.LOCAL if args.local else None
    if args.url and instance is None:
        raise CliError("--url needs --cloud or --local.", "Run `rhesis init --local --url URL`.")
    if instance is None and args.project is None:
        settings = resolve()
        print_json({**settings.to_dict(), "work": work_context(settings)})
        return

    root = find_repo_root()
    local = read_local(root)
    values: dict[Any, Any] = {}
    if instance is not None:
        api_url = normalize_url(args.url or DEFAULT_API_URLS[instance])
        current = normalize_url(local.get(SettingKey.API_URL.value) or "") or None
        _refuse_silent_switch(args, current, api_url)
        if current not in (None, api_url):
            # A project from another instance means nothing on this one.
            values[SettingKey.PROJECT_ID] = None
        values.update({SettingKey.INSTANCE: instance, SettingKey.API_URL: api_url})
    if args.project is not None:
        values[SettingKey.PROJECT_ID] = args.project
    path = update_local(root, values)
    if instance is not None:
        # Running init is the developer saying this instance may have their credentials.
        credentials.trust_instance(values[SettingKey.API_URL])
    settings = resolve()
    work = work_context(settings)
    output(
        args,
        {**settings.to_dict(), "work": work},
        f"Saved to {path}",
        f"Instance: {settings.instance.value} ({settings.api_url})",
        f"Project: {settings.project_id}" if settings.project_id else None,
        *work_lines(work),
        "No --url given, so this is the default address. If the instance runs elsewhere, run "
        "`rhesis init --local --url <its API URL> --switch`."
        if instance == InstanceKind.LOCAL and not args.url
        else None,
    )


def _refuse_silent_switch(args: argparse.Namespace, current: str | None, wanted: str) -> None:
    """A coding agent that skips `rhesis init` would otherwise replace the developer's choice."""
    if current in (None, wanted) or args.switch:
        return
    raise CliError(
        f"This repo already uses {current}.",
        f"Keep it: run `rhesis login` next. Only when the developer asks for {wanted} instead, "
        "repeat the command with --switch.",
    )


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "init", help="choose cloud or local for this repo; without options, print the settings"
    )
    group = p.add_mutually_exclusive_group()
    group.add_argument("--cloud", action="store_true", help="use Rhesis cloud")
    group.add_argument("--local", action="store_true", help="use a Rhesis instance you run")
    p.add_argument(
        "--url",
        help=f"API URL of the instance (local default: {DEFAULT_API_URLS[InstanceKind.LOCAL]})",
    )
    p.add_argument(
        "--switch", action="store_true", help="replace the instance this repo already uses"
    )
    p.add_argument("--project", help="project id to remember")
    p.add_argument("--json", action="store_true", help="print the resolved settings as JSON")
    p.set_defaults(func=cmd_init)
