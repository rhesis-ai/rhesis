"""Which checkout and git branch a call comes from.

The rhesis CLI and `rhesis mcp` send these headers on every call made from a git checkout, so
Rhesis groups a coding agent's work by checkout and branch without anyone naming it.
"""

from __future__ import annotations

import os
import time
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

#: How long the remote's answer is good for: a sync asks once per file.
REMOTE_CACHE_SECONDS = 30.0
#: What Rhesis takes for the default branch when nothing says which one it is.
USUAL_DEFAULT_BRANCHES = ("main", "master")
_remote_commits: dict[tuple[str, str], tuple[float, str | None]] = {}


def _git(root: Path, *args: str) -> str | None:
    result = run_git(root, *args)
    if result is None or result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _succeeds(root: Path, *args: str) -> bool:
    result = run_git(root, *args)
    return result is not None and result.returncode == 0


def current_branch(root: Path) -> str:
    """The branch checked out, the short commit when detached, else main."""
    return (
        _git(root, "branch", "--show-current")
        or _git(root, "rev-parse", "--short", "HEAD")
        or "main"
    )


def default_branch(root: Path) -> str | None:
    """The remote's default branch if known. A CI checkout often doesn't, so it asks there."""
    head = _git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if head:
        return head.removeprefix("origin/")
    answer = _git(root, "ls-remote", "--symref", "origin", "HEAD") if os.environ.get("CI") else None
    # "ref: refs/heads/main\tHEAD", then "<commit>\tHEAD"
    words = (answer or "").split()
    return words[1].removeprefix("refs/heads/") if words[:1] == ["ref:"] else None


def work_branch(root: Path) -> str:
    """The branch checked out. A CI job checks out a commit, which is the default branch when
    the remote's is at it, and a pull request's branch when GitHub names one."""
    if os.environ.get("CI") and _git(root, "branch", "--show-current") is None:
        default = default_branch(root)
        if default and _remote_commit(root, default) == _git(root, "rev-parse", "HEAD"):
            return default
        source = os.environ.get("GITHUB_HEAD_REF")
        # Never one that Rhesis could take for the default branch, such as a fork's own main.
        if source and default and source not in (default, *USUAL_DEFAULT_BRANCHES):
            return source
    return current_branch(root)


def _remote_commit(root: Path, branch: str) -> str | None:
    """The commit the remote's ``branch`` is at. A remote that doesn't answer, such as in a CI
    job without git access, leaves what was last fetched; without a remote, it is HEAD."""
    if _git(root, "config", "--get", "remote.origin.url") is None:
        return _git(root, "rev-parse", "HEAD")
    now = time.monotonic()
    key = (str(root), branch)
    if key in _remote_commits and now - _remote_commits[key][0] < REMOTE_CACHE_SECONDS:
        return _remote_commits[key][1]
    answer = _git(root, "ls-remote", "origin", f"refs/heads/{branch}")
    commit = (
        answer.split()[0]
        if answer
        else _git(root, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}")
    )
    _remote_commits[key] = (now, commit)
    return commit


def _is_the_remotes(root: Path, path: Path | None, branch: str) -> bool:
    """Whether the checkout has all of the remote's ``branch``, and the file (without one, every
    tracked file) is as it is there: not an old copy, nor an edit still to be pushed."""
    commit = _remote_commit(root, branch)
    if commit is None or not _succeeds(root, "merge-base", "--is-ancestor", commit, "HEAD"):
        return False
    if path is None:
        return _succeeds(root, "diff", "--quiet", commit, "--")
    in_commit = _succeeds(root, "cat-file", "-e", f"{commit}:./{path.resolve().name}")
    return in_commit and _succeeds(root, "diff", "--quiet", commit, "--", path.resolve().name)


def file_source(path: Path | None) -> dict[str, Any]:
    """Where a test set's file is, for a sync: the repository, the path in it, the branch and
    commit. Without a path, the working folder's; outside a git checkout, only the path.

    ``on_default_branch`` lets the sync change what everyone sees, so it takes more than being
    on that branch: see ``_is_the_remotes``."""
    folder = path.resolve().parent if path else Path.cwd()
    top = _git(folder, "rev-parse", "--show-toplevel")
    if top is None:
        return {"path": path.name} if path else {}
    default = default_branch(folder)
    branch = work_branch(folder)
    remote = _git(folder, "config", "--get", "remote.origin.url")
    on_default = branch == default if default else branch in USUAL_DEFAULT_BRANCHES
    source = {
        "remote_url": remote_without_credentials(remote) if remote else None,
        "path": path.resolve().relative_to(Path(top).resolve()).as_posix() if path else None,
        "branch": branch,
        "commit": _git(folder, "rev-parse", "HEAD"),
        "on_default_branch": on_default and _is_the_remotes(folder, path, branch),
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
        BRANCH_HEADER: work_branch(repo_root),
        REPO_NAME_HEADER: Path(top).name,
    }
    root = repo_root
    remote = _git(root, "config", "--get", "remote.origin.url")
    if remote:
        headers[REMOTE_HEADER] = remote_without_credentials(remote)
    return headers
