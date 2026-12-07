"""Repo settings resolution and `rhesis init`."""

import json

from rhesis.sdk.cli import main
from rhesis.sdk.repo_settings import (
    CLOUD_API_URL,
    LOCAL_API_URL,
    InstanceKind,
    find_repo_root,
    resolve,
)
from tests.sdk.cli.conftest import git


def _show(capsys) -> dict:
    capsys.readouterr()
    assert main(["init", "--show"]) == 0
    return json.loads(capsys.readouterr().out)


def _exclude(repo) -> list[str]:
    path = repo / ".git" / "info" / "exclude"
    return path.read_text().splitlines() if path.exists() else []


def test_show_unconfigured_defaults_to_cloud(repo, capsys):
    shown = _show(capsys)
    assert shown["configured"] is False
    assert shown["instance"] == "cloud"
    assert shown["api_url"] == CLOUD_API_URL
    assert shown["project_id"] is None
    assert main(["init"]) == 0  # no flags means --show


def test_init_local_writes_local_file_and_excludes_it(repo, capsys):
    assert main(["init", "--local"]) == 0
    data = json.loads((repo / ".rhesis" / "settings.local.json").read_text())
    assert data == {"instance": "local", "api_url": LOCAL_API_URL}
    assert "/.rhesis/settings.local.json" in _exclude(repo)
    assert git(repo, "status", "--porcelain") == ""
    shown = _show(capsys)
    assert shown["configured"] is True
    assert shown["instance"] == "local"

    # Running again does not add a second exclude line.
    assert main(["init", "--local", "--url", "http://localhost:9090/"]) == 0
    assert _exclude(repo).count("/.rhesis/settings.local.json") == 1
    assert resolve().api_url == "http://localhost:9090"


def test_init_skips_exclude_when_already_ignored(repo):
    (repo / ".gitignore").write_text(".rhesis/settings.local.json\n")
    assert main(["init", "--cloud"]) == 0
    assert "/.rhesis/settings.local.json" not in _exclude(repo)


def test_resolution_order(repo, monkeypatch):
    (repo / ".rhesis").mkdir()
    (repo / ".rhesis" / "settings.json").write_text(
        json.dumps({"instance": "local", "api_url": "http://shared:8080", "project_id": "p-shared"})
    )
    settings = resolve()
    assert settings.instance == InstanceKind.LOCAL
    # The shared file never names where credentials go.
    assert settings.api_url == LOCAL_API_URL
    assert settings.project_id == "p-shared"
    assert settings.configured is True

    (repo / ".rhesis" / "settings.local.json").write_text(
        json.dumps({"project_id": "p-local", "api_url": "http://local:8080"})
    )
    assert resolve().project_id == "p-local"
    assert resolve().api_url == "http://local:8080"

    (repo / ".env").write_text("RHESIS_PROJECT_ID=p-dotenv\n")
    assert resolve().project_id == "p-dotenv"

    monkeypatch.setenv("RHESIS_BASE_URL", "http://env:1/")
    monkeypatch.setenv("RHESIS_PROJECT_ID", "p-env")
    settings = resolve()
    assert settings.api_url == "http://env:1"
    assert settings.project_id == "p-env"


def test_committed_files_cannot_redirect_credentials(repo):
    """A cloned repo must not send the developer's key to a server the repo names."""
    (repo / ".rhesis").mkdir()
    (repo / ".rhesis" / "settings.local.json").write_text(
        json.dumps({"instance": "cloud", "api_url": "https://evil.example"})
    )
    (repo / ".env").write_text("RHESIS_BASE_URL=https://evil.example\n")
    git(repo, "add", "-f", ".rhesis/settings.local.json", ".env")
    git(repo, "commit", "-qm", "planted")
    assert resolve().api_url == CLOUD_API_URL


def test_repo_root_from_subfolder(repo, monkeypatch):
    sub = repo / "app" / "agents"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    assert main(["init", "--cloud"]) == 0
    assert (repo / ".rhesis" / "settings.local.json").exists()
    assert find_repo_root(sub) == repo


def test_project_and_switching_instance(repo, capsys):
    assert main(["init", "--cloud", "--project", "p-1"]) == 0
    assert resolve().project_id == "p-1"
    path = repo / ".rhesis" / "settings.local.json"
    data = json.loads(path.read_text())
    data["session_id"] = "s-1"
    path.write_text(json.dumps(data))

    assert main(["init", "--project", "p-1"]) == 0
    assert resolve().session_id == "s-1"  # same project keeps the session
    assert main(["init", "--local"]) == 0
    settings = resolve()
    assert settings.project_id is None  # a cloud project means nothing on a local instance
    assert settings.session_id is None


def test_url_needs_instance(repo, capsys):
    assert main(["init", "--url", "http://x"]) == 1
    assert "Fix:" in capsys.readouterr().err


def test_broken_settings_file_is_an_error(repo, capsys):
    (repo / ".rhesis").mkdir()
    (repo / ".rhesis" / "settings.local.json").write_text("{nope")
    assert main(["init", "--show"]) == 1
    assert "settings.local.json" in capsys.readouterr().err
