"""Every call says which checkout and branch it is from; `rhesis discard`; and init showing
this checkout's branch and environment without calling Rhesis."""

import json

import pytest

from rhesis.sdk.cli import agent_commands, main
from rhesis.sdk.repo_settings import resolve
from tests.sdk.cli.conftest import Reply, git


def _headers(request) -> dict[str, str]:
    return {k.lower(): v for k, v in request.headers.items()}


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


def test_every_call_names_the_saved_project(api, api_key):
    api.route("GET", "/test_runs/r-1/summary", Reply(200, {"run": {"status": "completed"}}))
    api.route("POST", "/mcp/", Reply(200, {"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}))

    assert main(["summary", "r-1"]) == 0
    assert main(["init", "--project", "p-1"]) == 0
    assert main(["summary", "r-1"]) == 0
    assert main(["tool"]) == 0

    before, after = api.calls("GET", "/test_runs/r-1/summary")
    assert "x-project-id" not in _headers(before)
    assert _headers(after)["x-project-id"] == "p-1"
    assert _headers(api.calls("POST", "/mcp/")[0])["x-project-id"] == "p-1"


def test_a_saved_project_that_cannot_be_opened_says_where_it_is_set(api, api_key, capsys):
    main(["init", "--project", "p-1"])
    refused = Reply(403, {"detail": "User is not a member of project p-1"})
    api.route("GET", "/test_runs/r-1/summary", refused)

    assert main(["summary", "r-1"]) == 1

    assert "Fix: This repo names that project in RHESIS_PROJECT_ID" in capsys.readouterr().err


DISCARD = "/dev_work/discard"
PREVIEW = "/dev_work/discard/preview"
DISCARDED = {"branch": "fix", "deleted": {"Requirement": 2, "TestSet": 1}, "kept": {"Tag": 1}}


@pytest.fixture
def terminal(monkeypatch):
    """A person at a terminal, who answers with what is put in the list."""
    answers = []

    def answer(prompt):
        if not answers:
            raise EOFError
        return answers.pop()

    monkeypatch.setattr(agent_commands, "_at_a_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", answer)
    return answers


def test_an_agent_discards_without_a_question(api, api_key, capsys):
    api.route("POST", DISCARD, Reply(200, DISCARDED))

    assert main(["discard"]) == 0

    out = capsys.readouterr().out
    assert "Moved what fix created on Rhesis to the recycle bin: 2 requirements, 1 test set." in out
    assert "outside this branch's work uses it: 1 tag" in out
    assert "Your files stay as they are." in out
    assert api.calls("POST", PREVIEW) == []


@pytest.mark.parametrize("typed, discards", [(["y"], 1), (["n"], 0), ([""], 0), ([], 0)])
def test_a_person_sees_what_goes_and_is_asked(api, api_key, capsys, terminal, typed, discards):
    api.route("POST", PREVIEW, Reply(200, DISCARDED))
    api.route("POST", DISCARD, Reply(200, DISCARDED))
    terminal += typed

    assert main(["discard"]) == 0

    out = capsys.readouterr().out
    assert "This moves what fix created on Rhesis to the recycle bin: 2 requirements" in out
    assert len(api.calls("POST", DISCARD)) == discards
    assert ("Nothing was discarded." in out) is not bool(discards)


def test_a_person_with_nothing_to_discard_is_not_asked(api, api_key, capsys, terminal):
    api.route("POST", PREVIEW, Reply(200, {"branch": "fix", "deleted": {}, "kept": {}}))
    assert main(["discard"]) == 0
    assert "Nothing to discard on fix." in capsys.readouterr().out


def test_init_show_includes_this_checkouts_work(api, api_key, repo, capsys):
    git(repo, "checkout", "-q", "-b", "fix/refunds")
    api.route("GET", "/test_runs/r-1/summary", Reply(200, {"run": {"status": "completed"}}))
    main(["summary", "r-1"])  # the first call names the checkout, so it has an id
    capsys.readouterr()

    assert main(["init"]) == 0

    shown = json.loads(capsys.readouterr().out)
    assert shown["work"] == {
        "branch": "fix/refunds",
        "environment": f"local-{resolve().checkout_id}",
    }
    assert api.calls("POST", "/dev_work/current") == []


def test_init_show_makes_no_checkout_id(api, repo, capsys):
    assert main(["init"]) == 0

    assert json.loads(capsys.readouterr().out)["work"]["environment"] is None
    assert resolve().checkout_id is None


def test_init_names_the_branch(api, repo, capsys):
    git(repo, "checkout", "-q", "-b", "fix/refunds")

    assert main(["init", "--local", "--url", api.url]) == 0

    assert "Branch: fix/refunds" in capsys.readouterr().out
