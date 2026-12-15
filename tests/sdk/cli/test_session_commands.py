"""`rhesis session start|show|update|log`."""

import json

from rhesis.sdk.cli import main
from rhesis.sdk.cli.session_commands import strip_credentials
from rhesis.sdk.repo_settings import resolve
from tests.sdk.cli.conftest import Reply, git

START_REPLY = {
    "session_id": "s-1",
    "url": "https://app.rhesis.ai/sessions/s-1",
    "project": {"id": "p-1", "name": "support-agent", "created": True},
    "instance": {
        "kind": "local",
        "model_ready": False,
        "problems": [{"code": "no_model", "message": "No model.", "fix": "Run link-cloud."}],
    },
    "budget_usd": 2.0,
    "approval_mode": "plan",
}


def test_strip_credentials():
    assert strip_credentials("https://user:tok@github.com/o/r.git") == "https://github.com/o/r.git"
    assert strip_credentials("https://github.com/o/r") == "https://github.com/o/r"
    assert strip_credentials("git@github.com:o/r.git") == "git@github.com:o/r.git"


def test_start(api, api_key, repo, capsys):
    git(repo, "remote", "add", "origin", "https://x-token:secret@github.com/acme/support-agent.git")
    api.route("POST", "/dev_sessions", Reply(201, START_REPLY))
    assert main(["session", "start", "make refunds safe", "--budget", "2", "--title", "T"]) == 0
    body = api.calls("POST", "/dev_sessions")[0].json
    assert body == {
        "request": "make refunds safe",
        "repo": {
            "name": "support-agent",
            "remote_url": "https://github.com/acme/support-agent.git",
            "checkout_id": resolve().checkout_id,
        },
        "title": "T",
        "budget_usd": 2.0,
    }
    out = capsys.readouterr().out
    assert "s-1" in out and "support-agent (new)" in out and "Fix: Run link-cloud." in out
    settings = resolve()
    assert (settings.session_id, settings.project_id, settings.project_name) == (
        "s-1",
        "p-1",
        "support-agent",
    )
    assert "/.rhesis/settings.local.json" in (repo / ".git/info/exclude").read_text()


def test_start_json_and_no_remote(api, api_key, capsys):
    api.route("POST", "/dev_sessions", Reply(201, START_REPLY))
    assert main(["session", "start", "x", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == START_REPLY
    body = api.calls("POST", "/dev_sessions")[0].json
    assert body["repo"]["remote_url"] is None
    # Only the developer sets the approval mode, on the session page.
    assert "approval_mode" not in body


def _store_session(repo):
    (repo / ".rhesis").mkdir(exist_ok=True)
    (repo / ".rhesis" / "settings.local.json").write_text(json.dumps({"session_id": "s-1"}))


def test_show_uses_stored_session(api, api_key, repo, capsys):
    _store_session(repo)
    reply = {"session_id": "s-1", "title": "T", "status": "active", "budget_usd": 2}
    api.route("GET", "/dev_sessions/s-1", Reply(body=reply))
    api.route("GET", "/dev_sessions/s-2", Reply(body={"session_id": "s-2"}))
    assert main(["session", "show"]) == 0
    assert "Status: active" in capsys.readouterr().out
    assert api.calls("GET", "/dev_sessions/s-1")[0].headers["x-rhesis-session"] == "s-1"
    assert main(["session", "show", "--session", "s-2", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"session_id": "s-2"}


def test_show_without_session(api, api_key, capsys):
    assert main(["session", "show"]) == 1
    assert "rhesis session start" in capsys.readouterr().err


def test_update(api, api_key, repo, capsys):
    plan = {"summary": "Answers support chats.", "flows": []}
    (repo / "plan.json").write_text(json.dumps(plan))
    waiting = {"state": "needed", "url": "http://x/sessions/s-9?approve=1", "next_step": "Send it."}
    api.route("PATCH", "/dev_sessions/s-9", Reply(body={"session_id": "s-9", "approval": waiting}))
    argv = ["session", "update", "s-9", "--plan-file", "plan.json", "--budget", "5", "--approved"]
    assert main(argv + ["--status", "kept"]) == 0
    body = api.calls("PATCH", "/dev_sessions/s-9")[0].json
    assert body == {
        "plan": plan,
        "budget_usd": 5.0,
        "status": "kept",
        "approved": True,
    }
    assert "Send it." in capsys.readouterr().out
    assert main(["session", "update", "s-9"]) == 1


def test_log_kinds(api, api_key, repo):
    _store_session(repo)
    api.route("POST", "/dev_sessions/s-1/events", Reply(201, {"event_id": "e-1"}))
    read = ["--kind", "read", "--file", "a.py=entry point", "--file", "b.py", "--summary", "S"]
    assert main(["session", "log", *read]) == 0
    change = ["--kind", "change", "--file", "a.py", "--file", "b.py", "--sha", "abc1234"]
    assert main(["session", "log", *change]) == 0
    assert main(["session", "log", "--kind", "note", "--text", "hello"]) == 0
    assert main(["session", "log", "--kind", "approval", "--budget", "3"]) == 0
    assert main(["session", "log", "--kind", "note"]) == 1
    bodies = [c.json for c in api.calls("POST", "/dev_sessions/s-1/events")]
    assert bodies == [
        {
            "kind": "read",
            "data": {
                "files": [{"path": "a.py", "why": "entry point"}, {"path": "b.py"}],
                "summary": "S",
            },
        },
        {"kind": "change", "data": {"files": ["a.py", "b.py"], "summary": None, "sha": "abc1234"}},
        {"kind": "note", "data": {"text": "hello"}},
        {"kind": "approval", "data": {"approved": "plan and budget", "budget_usd": 3.0}},
    ]


def test_server_error_detail(api, api_key, capsys):
    detail = {
        "code": "ambiguous_project",
        "message": "Two projects match.",
        "fix": "Pass --project-id.",
    }
    api.route("POST", "/dev_sessions", Reply(409, {"detail": detail}))
    assert main(["session", "start", "x"]) == 1
    err = capsys.readouterr().err
    assert "Two projects match." in err and "Pass --project-id." in err


def test_a_refused_plan_names_the_fields(api, api_key, repo, capsys):
    (repo / "plan.json").write_text(json.dumps({"riskiest_flow": "x"}))
    errors = [
        {
            "type": "extra_forbidden",
            "loc": ["body", "plan", "riskiest_flow"],
            "msg": "Extra inputs are not permitted",
        },
        {"type": "missing", "loc": ["body", "plan", "summary"], "msg": "Field required"},
    ]
    api.route("PATCH", "/dev_sessions/s-9", Reply(422, {"detail": errors}))
    assert main(["session", "update", "s-9", "--plan-file", "plan.json"]) == 1
    err = capsys.readouterr().err
    assert "plan.riskiest_flow: Extra inputs are not permitted" in err
    assert "plan.summary: Field required" in err
