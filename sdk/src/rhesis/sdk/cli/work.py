"""This checkout's work on the instance: its project, branch and environment.

`rhesis init` and `rhesis login` ask for it, which also makes this checkout's work the
current one, so a coding agent using the hosted MCP server joins it without naming anything.
"""

from __future__ import annotations

from typing import Any

from rhesis.sdk.cli.common import Api, CliError, problem_lines
from rhesis.sdk.repo_settings import RepoSettings


def work_context(settings: RepoSettings) -> dict[str, Any] | None:
    """The work context, or None when not signed in, outside a checkout or unreachable."""
    try:
        api = Api(settings)
        if not api.work_headers:
            return None
        return api.request("POST", "/dev_sessions/current")
    except CliError:
        return None


def work_lines(work: dict[str, Any] | None) -> list[str]:
    if not work:
        return []
    project = work.get("project") or {}
    created = " (new)" if project.get("created") else ""
    instance = work.get("instance") or {}
    lines = [
        f"Project: {project.get('name')}{created}",
        f"Branch: {work.get('branch')}; this checkout's agent registers as "
        f"{work.get('environment')}",
    ]
    if instance and not instance.get("model_ready", True):
        lines.append(f"Models are not ready on this {instance.get('kind', '')} instance.")
    return lines + problem_lines(instance.get("problems") or [])
