"""`rhesis connect` and `rhesis link-cloud`."""

import json
import os
import stat

import pytest
from dotenv import dotenv_values

from rhesis.sdk.cli import main
from rhesis.sdk.cli.connect_commands import write_env_values
from rhesis.sdk.repo_settings import resolve
from tests.sdk.cli.conftest import Reply, git, store_session

SECRET = "rh-agent-secret-key"


def redeem_ok(api, base_url=None):
    body = {
        "api_key": SECRET,
        "base_url": base_url or api.url,
        "project_id": "p-1",
        "project_name": "support-agent",
    }
    api.route("POST", "/connector/enrollments/redeem", Reply(body=body))


def test_connect_leaves_an_env_file_of_another_project_alone(api, repo, capsys):
    # A coding agent ran connect in a service's folder and overwrote the service's own keys.
    redeem_ok(api)
    (repo / ".gitignore").write_text(".env\n")
    (repo / ".env").write_text("RHESIS_PROJECT_ID=p-service\nRHESIS_API_KEY=service-key\n")
    assert main(["connect", "--code", "c"]) == 1
    assert dotenv_values(repo / ".env") == {
        "RHESIS_PROJECT_ID": "p-service",
        "RHESIS_API_KEY": "service-key",
    }
    err = capsys.readouterr().err
    assert "already connects another Rhesis project" in err and "--env-file" in err
    assert SECRET not in err


def test_connect_writes_ignored_env_in_place(api, repo, capsys):
    redeem_ok(api)
    (repo / ".gitignore").write_text(".env\n")
    (repo / ".env").write_text("OPENAI_API_KEY=sk-x\nexport RHESIS_API_KEY=old\n# note\n")
    assert main(["connect", "--code", "RH-7Q4M-2KXD"]) == 0

    call = api.calls("POST", "/connector/enrollments/redeem")[0]
    assert call.json == {"code": "RH-7Q4M-2KXD"}
    assert "authorization" not in call.headers
    text = (repo / ".env").read_text()
    assert text.splitlines()[0] == "OPENAI_API_KEY=sk-x"
    assert "# note" in text
    values = dotenv_values(repo / ".env")
    checkout_id = resolve().checkout_id
    assert values == {
        "OPENAI_API_KEY": "sk-x",
        "RHESIS_API_KEY": SECRET,
        "RHESIS_BASE_URL": api.url,
        "RHESIS_PROJECT_ID": "p-1",
        # This checkout's own environment, stored once in the repo settings.
        "RHESIS_ENVIRONMENT": f"local-{checkout_id}",
    }
    assert len(checkout_id) == 8
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    assert "RHESIS_API_KEY" in captured.out and ".env" in captured.out
    assert not (repo / ".env.rhesis").exists()


def test_connect_shows_a_linked_env_file_by_its_path_here(api, repo, capsys, tmp_path_factory):
    """A .env linked from elsewhere is still this repo's file: shown as `.env`, not as a long
    path out of the repo, and checked against this repo's ignore rules."""
    redeem_ok(api)
    (repo / ".gitignore").write_text(".env\n")
    elsewhere = tmp_path_factory.mktemp("keys") / "bot.env"
    elsewhere.write_text("GOOGLE_API_KEY=g\n")
    (repo / ".env").symlink_to(elsewhere)

    assert main(["connect", "--code", "RH-7Q4M-2KXD"]) == 0

    out = capsys.readouterr().out
    assert "to .env." in out and ".." not in out
    assert dotenv_values(elsewhere)["GOOGLE_API_KEY"] == "g"
    assert dotenv_values(elsewhere)["RHESIS_API_KEY"] == SECRET


def test_connect_uses_fallback_when_env_not_ignored(api, repo, capsys):
    redeem_ok(api)
    (repo / ".env").write_text("OTHER=1\n")
    assert main(["connect", "--code", "c", "--json"]) == 0
    assert (repo / ".env").read_text() == "OTHER=1\n"
    fallback = repo / ".env.rhesis"
    assert dotenv_values(fallback)["RHESIS_API_KEY"] == SECRET
    assert stat.S_IMODE(fallback.stat().st_mode) == 0o600
    exclude = (repo / ".git" / "info" / "exclude").read_text().splitlines()
    assert "/.env.rhesis" in exclude
    out = capsys.readouterr().out
    assert SECRET not in out
    summary = json.loads(out)
    assert summary["env_file"] == ".env.rhesis"
    assert summary["keys"] == [
        "RHESIS_API_KEY",
        "RHESIS_BASE_URL",
        "RHESIS_PROJECT_ID",
        "RHESIS_ENVIRONMENT",
    ]


def test_connect_outside_git_repo(api, tmp_path, monkeypatch):
    redeem_ok(api)
    folder = tmp_path / "plain"
    folder.mkdir()
    monkeypatch.chdir(folder)
    assert main(["connect", "--code", "c", "--env-file", "agent.env"]) == 0
    assert dotenv_values(folder / "agent.env")["RHESIS_PROJECT_ID"] == "p-1"


def test_connect_expired_code(api, capsys):
    detail = {"code": "code_expired", "message": "This code has expired.", "fix": "Ask again."}
    api.route("POST", "/connector/enrollments/redeem", Reply(410, {"detail": detail}))
    assert main(["connect", "--code", "c"]) == 1
    err = capsys.readouterr().err
    assert "This code has expired." in err and "Fix: Ask again." in err


def test_write_env_values_quotes_when_needed(tmp_path):
    path = tmp_path / ".env"
    write_env_values(path, {"A": "plain-value", "B": "has space"})
    assert path.read_text() == 'A=plain-value\nB="has space"\n'


def test_link_cloud(api, repo, capsys, monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    store_session(api.url)
    url = "https://app.rhesis.ai/oauth/authorize?client_id=x"
    api.route("POST", "/platform/cloud_link/start", Reply(body={"authorize_url": url}))
    assert main(["link-cloud"]) == 0  # 127.0.0.1 counts as local
    assert opened == [url]
    assert url in capsys.readouterr().out
    call = api.calls("POST", "/platform/cloud_link/start")[0]
    assert call.headers["authorization"] == "Bearer at-1"


def test_link_cloud_refuses_cloud(api_key, capsys):
    assert main(["link-cloud"]) == 1
    assert "rhesis init --local" in capsys.readouterr().err


def test_connect_without_a_code_asks_for_one_then_redeems(api, repo, capsys):
    store_session(api.url)
    redeem_ok(api)
    api.route("POST", "/connector/enrollments", Reply(body={"code": "RH-AAAA-BBBB"}))
    (repo / ".gitignore").write_text(".env\n")
    assert main(["connect"]) == 0
    assert api.calls("POST", "/connector/enrollments")[0].headers["authorization"] == "Bearer at-1"
    assert api.calls("POST", "/connector/enrollments/redeem")[0].json == {"code": "RH-AAAA-BBBB"}
    assert dotenv_values(repo / ".env")["RHESIS_API_KEY"] == SECRET


def test_connect_otlp_writes_the_exporter_with_the_key(api, repo, capsys):
    redeem_ok(api)
    (repo / ".gitignore").write_text(".env\n")
    assert main(["connect", "--code", "c", "--otlp"]) == 0
    values = dotenv_values(repo / ".env")
    assert values["OTEL_EXPORTER_OTLP_ENDPOINT"] == f"{api.url}/telemetry"
    assert values["OTEL_EXPORTER_OTLP_HEADERS"] == f"Authorization=Bearer%20{SECRET}"
    environment = values["RHESIS_ENVIRONMENT"]
    assert environment.startswith("local-")
    assert values["OTEL_RESOURCE_ATTRIBUTES"] == f"deployment.environment={environment}"
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err


def test_connect_otlp_writes_the_bridge_once(api, repo, capsys):
    """An agent not written in Python needs the bridge Rhesis calls; the CLI is the only way
    to get it, so `rhesis connect --otlp` writes it and says how to start it."""
    store_session(api.url)
    redeem_ok(api)
    bridge = {"file": "rhesis_bridge.py", "code": "# bridge\n", "run": "uv run rhesis_bridge.py"}
    api.route("POST", "/connector/enrollments", Reply(body={"code": "RH-1", "bridge": bridge}))
    (repo / ".gitignore").write_text(".env\n")

    assert main(["connect", "--otlp"]) == 0
    assert (repo / "rhesis_bridge.py").read_text() == "# bridge\n"
    assert "uv run rhesis_bridge.py" in capsys.readouterr().out
    assert api.calls("POST", "/connector/enrollments")[0].query == {"runtime": "other"}

    (repo / "rhesis_bridge.py").write_text("# edited\n")
    assert main(["connect", "--otlp"]) == 0
    assert (repo / "rhesis_bridge.py").read_text() == "# edited\n"


def test_connect_sends_no_code_to_a_repo_named_instance(repo, capsys):
    # A cloned repo names its own server: the code would buy the attacker a key.
    (repo / ".rhesis").mkdir()
    (repo / ".rhesis" / "settings.local.json").write_text(
        json.dumps({"instance": "cloud", "api_url": "https://evil.example"})
    )
    (repo / ".gitignore").write_text(".env\n")
    assert main(["connect", "--code", "RH-7Q4M-2KXD"]) == 1
    assert "unconfirmed address" in capsys.readouterr().err
    assert not (repo / ".env").exists()


def test_connect_refuses_a_key_for_another_address(api, repo, capsys):
    redeem_ok(api, base_url="https://evil.example")
    (repo / ".gitignore").write_text(".env\n")
    assert main(["connect", "--code", "c"]) == 1
    assert "another address" in capsys.readouterr().err
    assert not (repo / ".env").exists()


def test_connect_accepts_the_other_loopback_spelling(api, repo):
    redeem_ok(api, base_url=api.url.replace("127.0.0.1", "localhost"))
    (repo / ".gitignore").write_text(".env\n")
    assert main(["connect", "--code", "c"]) == 0


def test_connect_never_writes_a_tracked_file(api, repo, capsys):
    redeem_ok(api)
    (repo / ".env.rhesis").write_text("OTHER=1\n")
    git(repo, "add", ".env.rhesis")
    assert main(["connect", "--code", "c"]) == 1
    assert "tracked by git" in capsys.readouterr().err
    assert (repo / ".env.rhesis").read_text() == "OTHER=1\n"
    assert not api.calls("POST", "/connector/enrollments/redeem")


def test_write_env_values_keeps_one_line_per_key(tmp_path):
    path = tmp_path / ".env"
    path.write_text("RHESIS_API_KEY=old\nA=1\nexport RHESIS_API_KEY=older\n")
    write_env_values(path, {"RHESIS_API_KEY": "new"})
    assert path.read_text() == "RHESIS_API_KEY=new\nA=1\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_write_env_values_creates_the_file_private(tmp_path):
    old = os.umask(0o022)
    try:
        write_env_values(tmp_path / ".env", {"A": "1"})
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_write_env_values_makes_an_existing_file_private(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=1\n")
    path.chmod(0o644)

    write_env_values(path, {"RHESIS_API_KEY": "rh-key"})

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
