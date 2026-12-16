"""This checkout's work: the branch Rhesis groups it by and the environment its agent uses.

Worked out here, from the repository and `.rhesis/settings.local.json`, with no call to Rhesis
and nothing written.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rhesis.environments import checkout_environment
from rhesis.sdk.repo_settings import RepoSettings, run_git
from rhesis.sdk.work_context import current_branch


def work_context(settings: RepoSettings) -> dict[str, Any] | None:
    """The branch and environment of this checkout, or None outside a checkout. The
    environment is None until the first call that names the checkout makes its id."""
    root = Path(settings.repo_root)
    inside = run_git(root, "rev-parse", "--show-toplevel")
    if inside is None or inside.returncode != 0:
        return None
    checkout = settings.checkout_id
    return {
        "branch": current_branch(root),
        "environment": checkout_environment(checkout) if checkout else None,
    }


def work_lines(work: dict[str, Any] | None) -> list[str]:
    if not work:
        return []
    if not work["environment"]:
        return [f"Branch: {work['branch']}"]
    return [f"Branch: {work['branch']}; this checkout's agent registers as {work['environment']}"]
