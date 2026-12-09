"""`rhesis init`: choose cloud or local for this repo and remember the project."""

from __future__ import annotations

import argparse
from typing import Any

from rhesis.sdk import credentials
from rhesis.sdk.cli.common import CliError, print_json, print_lines
from rhesis.sdk.repo_settings import (
    DEFAULT_API_URLS,
    InstanceKind,
    SettingKey,
    find_repo_root,
    normalize_url,
    read_files,
    resolve,
    update_local,
)


def cmd_init(args: argparse.Namespace) -> None:
    instance = InstanceKind.CLOUD if args.cloud else InstanceKind.LOCAL if args.local else None
    if args.url and instance is None and not args.show:
        raise CliError("--url needs --cloud or --local.", "Run `rhesis init --local --url URL`.")
    if args.show or (instance is None and args.project is None):
        print_json(resolve().to_dict())
        return

    root = find_repo_root()
    _, local = read_files(root)
    values: dict[Any, Any] = {}
    if instance is not None:
        api_url = normalize_url(args.url or DEFAULT_API_URLS[instance])
        if local.get(SettingKey.API_URL.value) not in (None, api_url):
            # A project or session from another instance means nothing on this one.
            values.update(
                {
                    SettingKey.PROJECT_ID: None,
                    SettingKey.PROJECT_NAME: None,
                    SettingKey.SESSION_ID: None,
                }
            )
        values.update({SettingKey.INSTANCE: instance, SettingKey.API_URL: api_url})
    if args.project is not None:
        if local.get(SettingKey.PROJECT_ID.value) != args.project:
            values[SettingKey.PROJECT_NAME] = None
            values[SettingKey.SESSION_ID] = None
        values[SettingKey.PROJECT_ID] = args.project
    path = update_local(root, values)
    if instance is not None:
        # Running init is the developer saying this instance may have their credentials.
        credentials.trust_instance(values[SettingKey.API_URL])
    settings = resolve()
    if args.json:
        print_json(settings.to_dict())
        return
    print_lines(
        f"Saved to {path}",
        f"Instance: {settings.instance.value} ({settings.api_url})",
        f"Project: {settings.project_id}" if settings.project_id else None,
        "No --url given, so this is the default address. If the instance runs elsewhere, run "
        "`rhesis init --local --url <its API URL>`."
        if instance == InstanceKind.LOCAL and not args.url
        else None,
    )


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("init", help="choose cloud or local for this repo")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--show", action="store_true", help="print the resolved settings as JSON")
    group.add_argument("--cloud", action="store_true", help="use Rhesis cloud")
    group.add_argument("--local", action="store_true", help="use a Rhesis instance you run")
    p.add_argument(
        "--url",
        help=f"API URL of the instance (local default: {DEFAULT_API_URLS[InstanceKind.LOCAL]})",
    )
    p.add_argument("--project", help="project id to remember")
    p.add_argument("--json", action="store_true", help="print the resolved settings as JSON")
    p.set_defaults(func=cmd_init)
