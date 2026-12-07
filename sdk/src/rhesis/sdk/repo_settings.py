"""Per-repository Rhesis settings: `.rhesis/settings.json` and `.rhesis/settings.local.json`.

The shared file is optional and may be committed. The local file holds this developer's choice
(cloud or local, instance URL, project, session) and is kept out of git through
`.git/info/exclude`. The CLI and `rhesis mcp` both read these files.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from dotenv import dotenv_values

SETTINGS_DIR = ".rhesis"
SHARED_FILE = "settings.json"
LOCAL_FILE = "settings.local.json"

CLOUD_API_URL = "https://api.rhesis.ai"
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
    SESSION_ID = "session_id"


DEFAULT_API_URLS = {InstanceKind.CLOUD: CLOUD_API_URL, InstanceKind.LOCAL: LOCAL_API_URL}


@dataclass
class RepoSettings:
    instance: InstanceKind
    api_url: str
    project_id: str | None
    project_name: str | None
    session_id: str | None
    configured: bool
    repo_root: str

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


def environment(cwd: Path | None = None, env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Process environment over the working directory's `.env`."""
    merged = read_dotenv(cwd)
    merged.update({k: v for k, v in (os.environ if env is None else env).items() if v})
    return merged


def read_files(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    folder = root / SETTINGS_DIR
    return _read_json(folder / SHARED_FILE), _read_json(folder / LOCAL_FILE)


def _parse_instance(value: Any) -> InstanceKind | None:
    try:
        return InstanceKind(value) if value else None
    except ValueError:
        return None


def _api_url(
    cwd: Path, root: Path, local: Mapping[str, Any], env: Mapping[str, str] | None
) -> str | None:
    """Where credentials get sent, so never from a file someone else committed.

    A cloned repo could otherwise point `rhesis mcp` at its own server and collect the
    developer's `RHESIS_API_KEY`. The shared settings file never sets it; `.env` and the
    local file only when git does not track them.
    """
    process = os.environ if env is None else env
    if process.get(ENV_BASE_URL):
        return process[ENV_BASE_URL]
    dotenv = cwd / ".env"
    if not is_git_tracked(dotenv) and read_dotenv(cwd).get(ENV_BASE_URL):
        return read_dotenv(cwd)[ENV_BASE_URL]
    if not is_git_tracked(root / SETTINGS_DIR / LOCAL_FILE):
        return local.get(SettingKey.API_URL.value)
    return None


def resolve(cwd: Path | None = None, env: Mapping[str, str] | None = None) -> RepoSettings:
    """Each key: environment, then the local file, then the shared file, then the default.

    The instance URL is the exception; see `_api_url`.
    """
    cwd = cwd or Path.cwd()
    root = find_repo_root(cwd)
    shared, local = read_files(root)
    environ = environment(cwd, env)

    def pick(key: SettingKey) -> Any:
        return local.get(key.value) or shared.get(key.value)

    file_instance = _parse_instance(pick(SettingKey.INSTANCE))
    instance = file_instance or InstanceKind.CLOUD
    api_url = _api_url(cwd, root, local, env) or DEFAULT_API_URLS[instance]
    return RepoSettings(
        instance=instance,
        api_url=normalize_url(api_url),
        project_id=environ.get(ENV_PROJECT_ID) or pick(SettingKey.PROJECT_ID),
        project_name=pick(SettingKey.PROJECT_NAME),
        session_id=pick(SettingKey.SESSION_ID),
        configured=file_instance is not None,
        repo_root=str(root),
    )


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


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    except OSError:
        return None


def is_git_repo(folder: Path) -> bool:
    result = _git(folder, "rev-parse", "--is-inside-work-tree")
    return result is not None and result.returncode == 0 and result.stdout.strip() == "true"


def is_git_tracked(path: Path) -> bool:
    if not path.exists():
        return False
    result = _git(path.parent, "ls-files", "--error-unmatch", "--", path.name)
    return result is not None and result.returncode == 0


def is_git_ignored(path: Path) -> bool:
    result = _git(path.parent, "check-ignore", "-q", str(path))
    return result is not None and result.returncode == 0


def ensure_git_excluded(root: Path, path: Path) -> bool:
    """Add `path` to the repo's `info/exclude` unless git already ignores it.

    Returns True when a line was added. Outside a git repo it does nothing.
    """
    if not is_git_repo(root) or is_git_ignored(path):
        return False
    top = _git(root, "rev-parse", "--show-toplevel")
    git_path = _git(root, "rev-parse", "--git-path", "info/exclude")
    if top is None or git_path is None or top.returncode or git_path.returncode:
        return False
    toplevel = Path(top.stdout.strip())
    exclude = Path(git_path.stdout.strip())
    if not exclude.is_absolute():
        exclude = root / exclude
    entry = "/" + path.resolve().relative_to(toplevel.resolve()).as_posix()
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text() if exclude.exists() else ""
    if entry in existing.splitlines():
        return False
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    with exclude.open("a") as fh:
        fh.write(f"{prefix}{entry}\n")
    return True
