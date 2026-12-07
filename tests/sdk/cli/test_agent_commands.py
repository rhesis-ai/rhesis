"""`rhesis check`, `rhesis run` and `rhesis summary`: the same routes as the MCP tools."""

import json

from rhesis.sdk.cli import agent_commands, main
from tests.sdk.cli.conftest import Reply

CHECK = {
    "state": "not_connected",
    "instance": {"kind": "local", "model_ready": True},
    "project": {"id": "p-1", "name": "support-agent"},
    "environment": "local",
    "functions": [],
    "probes": [],
    "traces": {"arriving": False, "last_seen_s": None, "source": None},
    "code": None,
    "problems": [{"code": "no_connection", "message": "Not connected.", "fix": "Start it."}],
}
ESTIMATE = {
    "dry_run": True,
    "conversations": 6,
    "tests": 2,
    "repeats": 3,
    "cost_usd": {"low": 0.01, "high": 0.03, "agent": None, "rhesis": {"low": 0.01, "high": 0.03}},
    "minutes": {"low": 0.5, "high": 1.0},
    "basis": "no earlier run",
    "budget": {"limit_usd": 2.0, "spent_usd": 0.0, "left_usd": 2.0, "fits": True},
    "execution": "parallel",
}
DONE = {
    "run": {"id": "r-1", "status": "completed", "origin": "local", "tests": 2, "repeats": 3},
    "verdict": "5 of 6 conversations passed every check",
    "metrics": [{"name": "Refund policy", "passed": 5, "of": 6}],
    "errors": 0,
    "not_judged": 0,
    "url": "https://app.rhesis.ai/sessions/s-1?run=r-1",
}


def test_check_prints_the_route_json_and_sends_the_session(api, api_key, capsys):
    api.route("GET", "/connector/check", Reply(body=CHECK))
    assert main(["check", "--function", "handle", "--session", "s-1", "--json"]) == 0
    call = api.calls("GET", "/connector/check")[0]
    assert call.query == {"environment": "local", "function": "handle"}
    assert call.headers["x-rhesis-session"] == "s-1"
    assert json.loads(capsys.readouterr().out) == CHECK


def test_check_plain_output_gives_each_fix(api, api_key, capsys):
    api.route("GET", "/connector/check", Reply(body=CHECK))
    assert main(["check", "--session", "s-1"]) == 0
    out = capsys.readouterr().out
    assert "State: not_connected" in out and "Fix: Start it." in out


def test_run_dry_run(api, api_key, capsys):
    api.route("POST", "/dev_sessions/s-1/runs", Reply(body=ESTIMATE))
    args = ["run", "--session", "s-1", "--test-set", "ts", "--function", "handle", "--dry-run"]
    assert main(args) == 0
    assert api.calls("POST", "/dev_sessions/s-1/runs")[0].json == {
        "test_set_id": "ts",
        "repeats": 3,
        "dry_run": True,
        "function": "handle",
    }
    out = capsys.readouterr().out
    assert "6 conversations (2 tests x 3 repeats)" in out and "0.01 to 0.03 USD" in out


def test_run_needs_a_session(api, api_key, capsys):
    assert main(["run", "--test-set", "ts", "--function", "handle"]) == 1
    assert "rhesis session start" in capsys.readouterr().err


def test_run_wait_polls_the_summary(api, api_key, capsys, monkeypatch):
    monkeypatch.setattr(agent_commands, "POLL_SECONDS", 0)
    started = {"test_run_id": "r-1", "task_id": "t", "status": "queued", "estimate": ESTIMATE}
    api.route("POST", "/dev_sessions/s-1/runs", Reply(body=started))
    replies = iter([{"run": {"id": "r-1", "status": "progress", "done": 2, "of": 6}}, DONE])
    api.route("GET", "/test_runs/r-1/summary", lambda request: Reply(body=next(replies)))
    args = ["run", "--session", "s-1", "--test-set", "ts", "--function", "handle", "--wait"]
    assert main([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == DONE
    assert len(api.calls("GET", "/test_runs/r-1/summary")) == 2


def test_summary_plain(api, api_key, capsys):
    api.route("GET", "/test_runs/r-1/summary", Reply(body=DONE))
    assert main(["summary", "r-1"]) == 0
    out = capsys.readouterr().out
    assert "Refund policy: 5 of 6" in out and "?run=r-1" in out
