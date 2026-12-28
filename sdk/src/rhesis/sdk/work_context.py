"""Which checkout and git branch a call comes from.

The rhesis CLI and `rhesis mcp` send these headers on every call made from a git checkout, so
Rhesis groups a coding agent's work by checkout and branch without anyone naming it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rhesis.dev_cycle import (
    BRANCH_HEADER,
    CHECKOUT_HEADER,
    REMOTE_HEADER,
    REPO_NAME_HEADER,
    remote_without_credentials,
)
from rhesis.sdk.repo_settings import ensure_checkout_id, run_git


def _git(root: Path, *args: str) -> str | None:
    result = run_git(root, *args)
    if result is None or result.returncode != 0:
        return None
    return result.stdout.strip() or None


def current_branch(root: Path) -> str:
    """The branch checked out, the short commit when detached, else main."""
    return (
        _git(root, "branch", "--show-current")
        or _git(root, "rev-parse", "--short", "HEAD")
        or "main"
    )


def _default_branch(root: Path) -> str | None:
    """The remote's default branch as the clone knows it; a CI checkout may not."""
    head = _git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    return head.removeprefix("origin/") if head else None


def file_source(path: Path | None) -> dict[str, Any]:
    """Where a test set's file is, for a sync: the repository, the path in it, the branch and
    commit. Without a path, the working folder's; outside a git checkout, only the path."""
    folder = path.resolve().parent if path else Path.cwd()
    top = _git(folder, "rev-parse", "--show-toplevel")
    if top is None:
        return {"path": path.name} if path else {}
    branch = current_branch(folder)
    default = _default_branch(folder)
    remote = _git(folder, "config", "--get", "remote.origin.url")
    source = {
        "remote_url": remote_without_credentials(remote) if remote else None,
        "path": path.resolve().relative_to(Path(top).resolve()).as_posix() if path else None,
        "branch": branch,
        "commit": _git(folder, "rev-parse", "HEAD"),
        "on_default_branch": branch == default if default else branch in ("main", "master"),
    }
    return {name: value for name, value in source.items() if value is not None}


def work_headers(repo_root: Path) -> dict[str, str]:
    """The headers for a call made from the repo at *repo_root* (where `.rhesis/` lives, so
    the checkout id is the one `rhesis connect` uses); none outside a git checkout."""
    top = _git(repo_root, "rev-parse", "--show-toplevel")
    if top is None:
        return {}
    headers = {
        CHECKOUT_HEADER: ensure_checkout_id(repo_root),
        BRANCH_HEADER: current_branch(repo_root),
        REPO_NAME_HEADER: Path(top).name,
    }
    root = repo_root
    remote = _git(root, "config", "--get", "remote.origin.url")
    if remote:
        headers[REMOTE_HEADER] = remote_without_credentials(remote)
    return headers
