"""The git state of the code this process runs: sha, branch and each dirty file's hash.

Sent to Rhesis so a run records which code it ran on. Never reads out file contents,
only their sha256.
"""

from __future__ import annotations

import copy
import hashlib
import os
import re
import subprocess
import threading
import time
from enum import Enum
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

REPO_ROOT_ENV = "RHESIS_REPO_ROOT"
MAX_DIRTY_FILES = 200
CACHE_SECONDS = 2.0
_GIT_TIMEOUT_S = 10
_DEFAULT_BRANCH_REFS = ("refs/remotes/origin/HEAD", "origin/main", "origin/master")
# git@host:org/repo, with no scheme.
_SCP_LIKE = re.compile(r"^(?:[^@/]+@)?(?P<host>[^:/]+):(?P<path>.+)$")

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_cache_lock = threading.Lock()


class FileStatus(str, Enum):
    MODIFIED = "modified"
    ADDED = "added"
    DELETED = "deleted"
    RENAMED = "renamed"
    UNTRACKED = "untracked"


class _GitError(Exception):
    pass


def empty_state(error: Optional[str] = None) -> dict[str, Any]:
    return {
        "repo_root_name": None,
        "git_sha": None,
        "branch": None,
        "remote_key": None,
        "dirty": None,
        "dirty_files": [],
        "dirty_files_truncated": False,
        "on_main": None,
        "error": error,
    }


def normalise_remote(remote_url: Optional[str]) -> Optional[str]:
    """``host/org/repo`` for a git remote, without credentials; matches the backend's key."""
    url = (remote_url or "").strip()
    if not url:
        return None
    if "://" in url:
        parts = urlsplit(url)
        host, path = parts.hostname, parts.path
    else:
        match = _SCP_LIKE.match(url)
        if match is None:
            return None
        host, path = match.group("host"), match.group("path")
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")].rstrip("/")
    if not host or not path:
        return None
    return f"{host.lower()}/{path}"


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, timeout=_GIT_TIMEOUT_S
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise _GitError(f"git {args[0]} failed: {exc}") from exc
    if check and result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip().splitlines()
        raise _GitError(f"git {args[0]} failed: {message[0] if message else result.returncode}")
    return result


def _out(result: subprocess.CompletedProcess) -> str:
    return result.stdout.decode(errors="replace").strip()


def _status_of(code: str) -> FileStatus:
    if code == "??":
        return FileStatus.UNTRACKED
    if "R" in code:
        return FileStatus.RENAMED
    if "D" in code:
        return FileStatus.DELETED
    if "A" in code:
        return FileStatus.ADDED
    return FileStatus.MODIFIED


def _parse_porcelain(raw: bytes) -> list[tuple[str, FileStatus]]:
    """``git status --porcelain=v1 -z``: a rename's entry is followed by its old path."""
    entries = raw.decode(errors="surrogateescape").split("\0")
    files: list[tuple[str, FileStatus]] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if "R" in code or "C" in code:
            i += 1  # skip the source path
        files.append((path, _status_of(code)))
    return files


def _file_hash(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _on_main(root: Path) -> Optional[bool]:
    for ref in _DEFAULT_BRANCH_REFS:
        if _git(root, "rev-parse", "--verify", "--quiet", ref, check=False).returncode != 0:
            continue
        return _git(root, "merge-base", "--is-ancestor", "HEAD", ref, check=False).returncode == 0
    return None


def _read(cwd: Path) -> dict[str, Any]:
    root = Path(_out(_git(cwd, "rev-parse", "--show-toplevel")))
    state = empty_state()
    state["repo_root_name"] = root.name
    head = _git(root, "rev-parse", "HEAD", check=False)
    state["git_sha"] = _out(head) if head.returncode == 0 else None
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False)
    state["branch"] = _out(branch) if branch.returncode == 0 else None
    remote = _git(root, "config", "--get", "remote.origin.url", check=False)
    state["remote_key"] = normalise_remote(_out(remote)) if remote.returncode == 0 else None

    # "all", so a file in a new folder gets its own hash rather than the folder hiding it.
    status = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    changed = sorted(_parse_porcelain(status.stdout))
    state["dirty"] = bool(changed)
    state["dirty_files_truncated"] = len(changed) > MAX_DIRTY_FILES
    state["dirty_files"] = [
        {"path": path, "status": file_status.value, "sha256": _file_hash(root / path)}
        for path, file_status in changed[:MAX_DIRTY_FILES]
    ]
    state["on_main"] = _on_main(root) if state["git_sha"] else None
    return state


def read_code_state(cwd: Optional[Path] = None) -> dict[str, Any]:
    """The code state of *cwd* (``RHESIS_REPO_ROOT``, else the working directory).

    Any git failure gives a state with ``error`` set and the rest empty. Cached 2 seconds.
    """
    base = Path(cwd or os.environ.get(REPO_ROOT_ENV) or Path.cwd()).resolve()
    key = str(base)
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return copy.deepcopy(hit[1])
    try:
        state = _read(base)
    except _GitError as exc:
        state = empty_state(str(exc))
    except OSError as exc:
        state = empty_state(f"could not read the working tree: {exc}")
    with _cache_lock:
        _cache[key] = (now, state)
    return copy.deepcopy(state)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
