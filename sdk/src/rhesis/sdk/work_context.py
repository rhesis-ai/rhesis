"""Which checkout and git branch a call comes from.

The rhesis CLI and `rhesis mcp` send these headers on every call made from a git checkout, so
Rhesis groups a coding agent's work by checkout and branch without anyone naming it.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from rhesis.sdk.repo_settings import ensure_checkout_id, run_git

CHECKOUT_HEADER = "X-Rhesis-Checkout"
BRANCH_HEADER = "X-Rhesis-Branch"
REMOTE_HEADER = "X-Rhesis-Remote"
REPO_NAME_HEADER = "X-Rhesis-Repo-Name"


def strip_credentials(remote: str) -> str:
    """Drop user info from a URL remote. scp-style `git@host:org/repo` has no secret to drop."""
    parts = urlsplit(remote)
    if not parts.scheme or "@" not in parts.netloc:
        return remote
    host = parts.netloc.rsplit("@", 1)[1]
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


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
        headers[REMOTE_HEADER] = strip_credentials(remote)
    return headers
