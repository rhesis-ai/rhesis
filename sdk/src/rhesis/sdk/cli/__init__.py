"""The `rhesis` command line."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from rhesis.sdk import __version__
from rhesis.sdk.cli import (
    agent_commands,
    auth_commands,
    connect_commands,
    evidence_commands,
    init_command,
    mcp_proxy,
    migrate_command,
    pull_command,
    serve_command,
    sync_command,
    tool_command,
)
from rhesis.sdk.cli.common import CliError, report_error
from rhesis.sdk.repo_settings import SettingsError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rhesis",
        description="Rhesis SDK - Testing and validation tools for GenAI applications",
    )
    parser.add_argument("--version", action="version", version=f"rhesis-sdk {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    auth_commands.register(sub)
    init_command.register(sub)
    connect_commands.register(sub)
    serve_command.register(sub)
    sync_command.register(sub)
    pull_command.register(sub)
    agent_commands.register(sub)
    evidence_commands.register(sub)
    tool_command.register(sub)
    migrate_command.register(sub)
    mcp_proxy.register(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        # A command may return an exit code, such as run's --fail-on.
        code = args.func(args)
    except CliError as error:
        report_error(error)
        return 1
    except SettingsError as error:
        report_error(CliError(str(error), "Fix or delete the file."))
        return 1
    except KeyboardInterrupt:
        return 1
    return code or 0


if __name__ == "__main__":
    sys.exit(main())
