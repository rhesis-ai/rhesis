"""Every call says which checkout and branch it is from; `rhesis discard`; and init showing
this checkout's branch and environment without calling Rhesis."""

import json

from rhesis.sdk.cli import main
from rhesis.sdk.repo_settings import resolve
from rhesis.sdk.work_context import strip_credentials
from tests.sdk.cli.conftest import Reply, git


def _headers(request) -> dict[str, str]:
    return {k.lower(): v for k, v in request.headers.items()}


def test_strip_credentials():
    assert strip_credentials("https://user:tok@github.com/o/r.git") == "https://github.com/o/r.git"
    assert strip_credentials("https://github.com/o/r") == "https://github.com/o/r"
    assert strip_credentials("git@github.com:o/r.git") == "git@github.com:o/r.git"


def test_every_call_names_the_checkout_and_branch(api, api_key, repo):
    git(repo, "checkout", "-q", "-b", "fix/refunds")
    git(repo, "remote", "add", "origin", "https://x-token:secret@github.com/acme/support-agent.git")
    api.route("GET", "/test_runs/r-1/summary", Reply(200, {"run": {"status": "completed"}}))

    assert main(["summary", "r-1"]) == 0

    headers = _headers(api.calls("GET", "/test_runs/r-1/summary")[0])
    assert headers["x-rhesis-checkout"] == resolve().checkout_id
    assert headers["x-rhesis-branch"] == "fix/refunds"
    assert headers["x-rhesis-repo-name"] == "support-agent"
    assert headers["x-rhesis-remote"] == "https://github.com/acme/support-agent.git"
    assert "x-rhesis-session" not in headers


def test_outside_a_checkout_no_context_is_sent(api, api_key, tmp_path, monkeypatch):
    elsewhere = tmp_path / "not-a-repo"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    api.route("GET", "/test_runs/r-1/summary", Reply(200, {"run": {"status": "completed"}}))

    assert main(["summary", "r-1"]) == 0

    headers = _headers(api.calls("GET", "/test_runs/r-1/summary")[0])
    assert not {"x-rhesis-checkout", "x-rhesis-branch", "x-rhesis-remote"} & set(headers)


def test_discard(api, api_key, capsys):
    api.route(
        "POST",
        "/dev_sessions/discard",
        Reply(200, {"branch": "main", "deleted": {"Requirement": 2, "TestSet": 1}}),
    )

    assert main(["discard"]) == 0

    out = capsys.readouterr().out
    assert "2 Requirement, 1 TestSet" in out and "recycle bin" in out


def test_init_show_includes_this_checkouts_work(api, api_key, repo, capsys):
    git(repo, "checkout", "-q", "-b", "fix/refunds")
    api.route("GET", "/test_runs/r-1/summary", Reply(200, {"run": {"status": "completed"}}))
    main(["summary", "r-1"])  # the first call names the checkout, so it has an id
    capsys.readouterr()

    assert main(["init", "--show"]) == 0

    shown = json.loads(capsys.readouterr().out)
    assert shown["work"] == {
        "branch": "fix/refunds",
        "environment": f"local-{resolve().checkout_id}",
    }
    assert api.calls("POST", "/dev_sessions/current") == []


def test_init_show_makes_no_checkout_id(api, repo, capsys):
    assert main(["init", "--show"]) == 0

    assert json.loads(capsys.readouterr().out)["work"]["environment"] is None
    assert resolve().checkout_id is None


def test_init_names_the_branch(api, repo, capsys):
    git(repo, "checkout", "-q", "-b", "fix/refunds")

    assert main(["init", "--local", "--url", api.url]) == 0

    assert "Branch: fix/refunds" in capsys.readouterr().out
