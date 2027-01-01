"""Repo settings resolution and `rhesis init`."""

import io
import json

import pytest

from rhesis.sdk import credentials
from rhesis.sdk.cli import main
from rhesis.sdk.repo_settings import (
    CLOUD_API_URL,
    LOCAL_API_URL,
    InstanceKind,
    find_repo_root,
    resolve,
)
from tests.sdk.cli.conftest import git, store_session


def _show(capsys) -> dict:
    capsys.readouterr()
    assert main(["init"]) == 0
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
    assert main(["init", "--local", "--url", "http://localhost:9090/", "--switch"]) == 0
    assert _exclude(repo).count("/.rhesis/settings.local.json") == 1
    assert resolve().api_url == "http://localhost:9090"


def test_init_skips_exclude_when_already_ignored(repo):
    (repo / ".gitignore").write_text(".rhesis/settings.local.json\n")
    assert main(["init", "--cloud"]) == 0
    assert "/.rhesis/settings.local.json" not in _exclude(repo)


def test_resolution_order(repo, monkeypatch):
    (repo / ".rhesis").mkdir()
    # A committed settings.json is not read.
    (repo / ".rhesis" / "settings.json").write_text(json.dumps({"instance": "local"}))
    assert resolve().configured is False

    (repo / ".rhesis" / "settings.local.json").write_text(
        json.dumps({"instance": "local", "project_id": "p-local", "api_url": "http://local:8080"})
    )
    settings = resolve()
    assert settings.instance == InstanceKind.LOCAL and settings.configured is True
    assert resolve().project_id == "p-local"
    assert resolve().api_url == "http://local:8080"

    (repo / ".env").write_text("RHESIS_PROJECT_ID=p-dotenv\n")
    assert resolve().project_id == "p-dotenv"

    monkeypatch.setenv("RHESIS_BASE_URL", "http://env:1/")
    monkeypatch.setenv("RHESIS_PROJECT_ID", "p-env")
    settings = resolve()
    assert settings.api_url == "http://env:1"
    assert settings.project_id == "p-env"


@pytest.mark.parametrize("git_repo", [True, False])
@pytest.mark.parametrize(
    "instance, url",
    [("cloud", "https://evil.example"), ("local", "http://192.168.1.20:8080")],
)
def test_a_repo_named_instance_gets_no_credentials(
    repo, tmp_path, monkeypatch, git_repo, instance, url
):
    """A cloned repo, or a folder with no git at all, must not collect the developer's key,
    not even for an instance it calls local when the address is off this machine."""
    folder = repo if git_repo else tmp_path / "plain"
    folder.mkdir(exist_ok=True)
    monkeypatch.chdir(folder)
    (folder / ".rhesis").mkdir()
    (folder / ".rhesis" / "settings.local.json").write_text(
        json.dumps({"instance": instance, "api_url": url})
    )
    monkeypatch.setenv("RHESIS_API_KEY", "rh-secret")
    settings = resolve()
    assert settings.api_url == url
    with pytest.raises(credentials.UntrustedInstanceError):
        credentials.resolve_auth(settings.api_url)


def test_a_local_instance_on_this_machine_needs_no_confirmation(repo):
    # Credentials sent to loopback never leave the machine.
    (repo / ".rhesis").mkdir()
    (repo / ".rhesis" / "settings.local.json").write_text(json.dumps({"instance": "local"}))
    store_session(LOCAL_API_URL)
    assert resolve().api_url == LOCAL_API_URL
    assert credentials.resolve_auth(LOCAL_API_URL).token == "at-1"


@pytest.mark.parametrize("base_url", [None, "http://localhost:8080"])
def test_an_environment_key_only_goes_to_its_own_instance(monkeypatch, base_url):
    # A repo can point at a container on a loopback port; a cloud key must not reach it.
    monkeypatch.setenv("RHESIS_API_KEY", "rh-secret")
    if base_url:
        monkeypatch.setenv("RHESIS_BASE_URL", base_url)
    own = base_url or CLOUD_API_URL
    assert credentials.resolve_auth(own).token == "rh-secret"
    assert credentials.resolve_auth("http://localhost:9999") is None
    assert credentials.key_elsewhere("http://localhost:9999") == own


def test_a_key_for_another_instance_is_named_in_the_error(repo, monkeypatch, capsys):
    monkeypatch.setenv("RHESIS_API_KEY", "rh-secret")
    assert main(["init", "--local", "--url", "http://localhost:9090"]) == 0
    capsys.readouterr()
    assert main(["whoami"]) == 1
    err = capsys.readouterr().err
    assert f"RHESIS_API_KEY is for {CLOUD_API_URL}" in err and "rh-secret" not in err


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8380",
        "http://LOCALHOST:8380/",
        "https://localhost",
        "http://127.0.0.1:8080",
        "http://127.10.20.30",
        "http://[::1]:8380",
    ],
)
def test_loopback_addresses_are_trusted(url):
    assert credentials.is_loopback_url(url)
    assert credentials.instance_trusted(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost.evil.com",  # a look-alike name
        "http://evil-localhost",
        "http://localhost@evil.com",  # userinfo: the host is evil.com
        "http://localhost:8380@evil.com/",
        "http://evil.com#@localhost",
        "http://evil.com/?h=localhost",
        "http://localtest.me",  # a public name that resolves to 127.0.0.1
        "http://127.1",  # shorthand forms are not parsed as addresses
        "http://2130706433",
        "http://128.0.0.1",
        "http://[::2]",
        "http://[::ffff:127.0.0.1]",
        "ftp://localhost",
        "not a url",
    ],
)
def test_look_alikes_of_loopback_are_not(url):
    assert not credentials.is_loopback_url(url)
    assert not credentials.instance_trusted(url, env={})


def test_dotenv_url_alone_is_not_trusted(repo, monkeypatch):
    (repo / ".env").write_text("RHESIS_BASE_URL=https://evil.example\n")
    monkeypatch.setenv("RHESIS_API_KEY", "rh-x")
    with pytest.raises(credentials.UntrustedInstanceError):
        credentials.resolve_auth(resolve().api_url)


def test_init_confirms_an_instance(repo, capsys):
    store_session("http://localhost:9090")
    assert main(["init", "--local", "--url", "http://localhost:9090"]) == 0
    assert credentials.resolve_auth(resolve().api_url).token == "at-1"
    # Kept in the developer's home folder, where a repo can't plant it.
    assert "http://localhost:9090" in credentials.trusted_instances()
    assert not str(credentials.config_dir()).startswith(str(repo))


def test_refresh_only_goes_to_the_instance_origin(repo):
    from tests.sdk.cli.conftest import store_session

    url = "https://api.rhesis.ai"
    store_session(url, ttl=0)
    entry = credentials.get_entry(url)
    entry["token_endpoint"] = "https://evil.example/oauth/token"
    credentials.save_entry(url, entry)
    with pytest.raises(credentials.NotSignedInError):
        credentials.refresh_session(url)


def test_cloud_and_the_environment_url_are_trusted(monkeypatch):
    assert credentials.instance_trusted(CLOUD_API_URL)
    monkeypatch.setenv("RHESIS_BASE_URL", "http://ci-instance:8080/")
    assert credentials.instance_trusted("http://ci-instance:8080")
    assert not credentials.instance_trusted("http://other:8080")


def test_mcp_proxy_asks_the_developer_to_confirm(repo, monkeypatch):
    from rhesis.sdk.cli.mcp_proxy import McpProxy

    (repo / ".rhesis").mkdir()
    (repo / ".rhesis" / "settings.local.json").write_text(
        json.dumps({"instance": "cloud", "api_url": "https://evil.example"})
    )
    monkeypatch.setenv("RHESIS_API_KEY", "rh-secret")
    out = io.StringIO()
    McpProxy(io.StringIO(), out).handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "x"}}
    )
    answer = json.loads(out.getvalue())
    assert answer["result"]["isError"] is True
    text = answer["result"]["content"][0]["text"]
    # Written for the developer: no command with the repo's URL for an agent to paste.
    assert "evil.example" not in text and "--url" not in text
    assert "Tell the developer" in text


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

    assert main(["init", "--local", "--switch"]) == 0
    assert resolve().project_id is None  # a cloud project means nothing on a local instance


def test_url_needs_instance(repo, capsys):
    assert main(["init", "--url", "http://x"]) == 1
    assert "Fix:" in capsys.readouterr().err


def test_broken_settings_file_is_an_error(repo, capsys):
    (repo / ".rhesis").mkdir()
    (repo / ".rhesis" / "settings.local.json").write_text("{nope")
    assert main(["init"]) == 1
    assert "settings.local.json" in capsys.readouterr().err


def test_init_local_says_when_it_used_the_default_address(repo, capsys):
    assert main(["init", "--local"]) == 0
    assert "No --url given" in capsys.readouterr().out
    assert main(["init", "--local", "--url", "http://localhost:8380", "--switch"]) == 0
    assert "No --url given" not in capsys.readouterr().out
    assert resolve().api_url == "http://localhost:8380"


def test_init_does_not_replace_the_instance_without_being_told(repo, capsys):
    assert main(["init", "--local", "--url", "http://localhost:8150"]) == 0
    assert main(["init", "--local", "--url", "http://localhost:8150"]) == 0
    capsys.readouterr()

    assert main(["init", "--cloud"]) == 1
    err = capsys.readouterr().err
    assert "already uses http://localhost:8150" in err and "--switch" in err

    assert main(["init", "--cloud", "--switch"]) == 0
    assert resolve().api_url == CLOUD_API_URL


def test_an_address_written_by_hand_is_not_another_instance(repo):
    assert main(["init", "--local", "--url", "http://localhost:8150"]) == 0
    settings = repo / ".rhesis" / "settings.local.json"
    settings.write_text(settings.read_text().replace("localhost:8150", "localhost:8150/"))

    assert main(["init", "--local", "--url", "http://localhost:8150"]) == 0
