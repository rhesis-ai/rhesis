"""Per-repository Rhesis settings: `.rhesis/settings.json` and `.rhesis/settings.local.json`.

The shared file is optional and may be committed. The local file holds this developer's choice
(cloud or local, instance URL, project, session) and is kept out of git through
`.git/info/exclude`. The CLI and `rhesis mcp` both read these files.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from dotenv import dotenv_values

from rhesis.environments import checkout_environment, is_checkout_id, new_checkout_id
from rhesis.sdk.config import DEFAULT_BASE_URL

SETTINGS_DIR = ".rhesis"
SHARED_FILE = "settings.json"
LOCAL_FILE = "settings.local.json"

CLOUD_API_URL = DEFAULT_BASE_URL
LOCAL_API_URL = "http://localhost:8080"

ENV_API_KEY = "RHESIS_API_KEY"
ENV_BASE_URL = "RHESIS_BASE_URL"
ENV_PROJECT_ID = "RHESIS_PROJECT_ID"


class InstanceKind(str, Enum):
    CLOUD = "cloud"
    LOCAL = "local"


class SettingKey(str, Enum):
    INSTANCE = "instance"
    API_URL = "api_url"
    PROJECT_ID = "project_id"
    PROJECT_NAME = "project_name"
    CHECKOUT_ID = "checkout_id"


DEFAULT_API_URLS = {InstanceKind.CLOUD: CLOUD_API_URL, InstanceKind.LOCAL: LOCAL_API_URL}


@dataclass
class RepoSettings:
    instance: InstanceKind
    api_url: str
    project_id: str | None
    project_name: str | None
    configured: bool
    repo_root: str
    checkout_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["instance"] = self.instance.value
        return data


def find_repo_root(start: Path | None = None) -> Path:
    """Nearest folder upwards holding `.rhesis/` or `.git`; the start folder when there is none."""
    start = (start or Path.cwd()).resolve()
    for folder in (start, *start.parents):
        if (folder / SETTINGS_DIR).is_dir() or (folder / ".git").exists():
            return folder
    return start


def checkout_environment_here(start: Path | None = None) -> str | None:
    """``local-<checkout id>`` when this process runs inside a checkout that `rhesis init` or
    `rhesis connect` set up, else None. The id lives in `.rhesis/settings.local.json`, which
    is never committed, so a deployed copy of the repo never takes a local environment."""
    try:
        _, local = read_files(find_repo_root(start))
    except SettingsError:
        return None
    checkout = local.get(SettingKey.CHECKOUT_ID.value)
    return checkout_environment(checkout) if is_checkout_id(checkout) else None


def normalize_url(url: str) -> str:
    return url.strip().rstrip("/")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise SettingsError(f"Could not read {path}: {exc}") from exc
    return data if isinstance(data, dict) else {}


class SettingsError(Exception):
    pass


def read_dotenv(cwd: Path | None = None) -> dict[str, str]:
    """The `.env` in the working directory, as `rhesis connect` writes it."""
    path = (cwd or Path.cwd()) / ".env"
    if not path.is_file():
        return {}
    return {k: v for k, v in dotenv_values(path).items() if v}


def read_files(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    folder = root / SETTINGS_DIR
    return _read_json(folder / SHARED_FILE), _read_json(folder / LOCAL_FILE)


def _parse_instance(value: Any) -> InstanceKind | None:
    try:
        return InstanceKind(value) if value else None
    except ValueError:
        return None


def _api_url(cwd: Path, local: Mapping[str, Any], env: Mapping[str, str] | None) -> str | None:
    """The instance to talk to. The shared (committed) file never names it.

    A URL from a file is not enough to send credentials there: `credentials.resolve_auth`
    only sends them to the cloud, to a URL from the process environment, or to one the
    developer confirmed with `rhesis init` (kept in their home folder, not the repo).
    """
    process = os.environ if env is None else env
    return (
        process.get(ENV_BASE_URL)
        or read_dotenv(cwd).get(ENV_BASE_URL)
        or local.get(SettingKey.API_URL.value)
    )


def resolve(cwd: Path | None = None, env: Mapping[str, str] | None = None) -> RepoSettings:
    """Each key: environment, then the local file, then the shared file, then the default.

    The instance URL is the exception; see `_api_url`.
    """
    cwd = cwd or Path.cwd()
    root = find_repo_root(cwd)
    shared, local = read_files(root)
    process = os.environ if env is None else env

    def pick(key: SettingKey) -> Any:
        return local.get(key.value) or shared.get(key.value)

    file_instance = _parse_instance(pick(SettingKey.INSTANCE))
    instance = file_instance or InstanceKind.CLOUD
    api_url = _api_url(cwd, local, env) or DEFAULT_API_URLS[instance]
    return RepoSettings(
        instance=instance,
        api_url=normalize_url(api_url),
        project_id=(
            process.get(ENV_PROJECT_ID)
            or read_dotenv(cwd).get(ENV_PROJECT_ID)
            or pick(SettingKey.PROJECT_ID)
        ),
        project_name=pick(SettingKey.PROJECT_NAME),
        configured=file_instance is not None,
        repo_root=str(root),
        # Only the local file: an id in the shared file would be the same in every clone.
        checkout_id=local.get(SettingKey.CHECKOUT_ID.value),
    )


_CHECKOUT_LOCK = threading.Lock()


def ensure_checkout_id(root: Path) -> str:
    """This checkout's id, made and stored on first use. Each worktree or clone gets its own,
    so two checkouts of one agent never answer each other's runs."""
    # `rhesis mcp` handles calls on threads; two first calls must not make two ids.
    with _CHECKOUT_LOCK:
        _shared, local = read_files(root)
        existing = local.get(SettingKey.CHECKOUT_ID.value)
        if is_checkout_id(existing):
            return existing
        checkout_id = new_checkout_id()
        update_local(root, {SettingKey.CHECKOUT_ID: checkout_id})
        return checkout_id


def update_local(root: Path, values: Mapping[str, Any]) -> Path:
    """Merge `values` into the local file (None removes a key) and keep the file out of git."""
    folder = root / SETTINGS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / LOCAL_FILE
    data = _read_json(path)
    for key, value in values.items():
        key = key.value if isinstance(key, SettingKey) else key
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value.value if isinstance(value, Enum) else value
    path.write_text(json.dumps(data, indent=2) + "\n")
    ensure_git_excluded(root, path)
    return path


def run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    except OSError:
        return None


def is_git_repo(folder: Path) -> bool:
    result = run_git(folder, "rev-parse", "--is-inside-work-tree")
    return result is not None and result.returncode == 0 and result.stdout.strip() == "true"


def is_git_ignored(path: Path) -> bool:
    result = run_git(path.parent, "check-ignore", "-q", str(path))
    return result is not None and result.returncode == 0


def is_git_tracked(path: Path) -> bool:
    result = run_git(path.parent, "ls-files", "--error-unmatch", str(path))
    return result is not None and result.returncode == 0


def ensure_git_excluded(root: Path, path: Path) -> None:
    """Add `path` to the repo's `info/exclude` unless git already ignores it. Outside a git
    repo it does nothing."""
    if not is_git_repo(root) or is_git_ignored(path):
        return
    top = run_git(root, "rev-parse", "--show-toplevel")
    git_path = run_git(root, "rev-parse", "--git-path", "info/exclude")
    if top is None or git_path is None or top.returncode or git_path.returncode:
        return
    toplevel = Path(top.stdout.strip())
    exclude = Path(git_path.stdout.strip())
    if not exclude.is_absolute():
        exclude = root / exclude
    entry = "/" + path.resolve().relative_to(toplevel.resolve()).as_posix()
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text() if exclude.exists() else ""
    if entry in existing.splitlines():
        return
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    with exclude.open("a") as fh:
        fh.write(f"{prefix}{entry}\n")
