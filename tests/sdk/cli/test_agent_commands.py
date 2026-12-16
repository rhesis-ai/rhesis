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
    "execution": "parallel",
}
DONE = {
    "run": {"id": "r-1", "status": "completed", "origin": "local", "tests": 2, "repeats": 3},
    "verdict": "5 of 6 conversations passed every check",
    "metrics": [{"name": "Refund policy", "passed": 5, "of": 6}],
    "errors": 0,
    "not_judged": 0,
    "url": "https://app.rhesis.ai/test-runs/r-1",
}


def test_check_prints_the_route_json_and_sends_the_session(api, api_key, capsys):
    api.route("GET", "/connector/check", Reply(body=CHECK))
    assert main(["check", "--function", "handle", "--session", "s-1", "--json"]) == 0
    call = api.calls("GET", "/connector/check")[0]
    # No environment: the route uses the session's checkout environment.
    assert call.query == {"function": "handle"}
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


def test_run_confirms_a_large_run(api, api_key):
    started = {"test_run_id": "r-1", "task_id": "t", "status": "queued", "estimate": ESTIMATE}
    api.route("POST", "/dev_sessions/s-1/runs", Reply(body=started))
    args = ["run", "--session", "s-1", "--test-set", "ts", "--function", "handle"]
    assert main([*args, "--confirm-large-run"]) == 0
    assert api.calls("POST", "/dev_sessions/s-1/runs")[0].json["confirm_large_run"] is True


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
    assert "Refund policy: 5 of 6" in out and "/test-runs/r-1" in out


def test_check_lists_probes(api, api_key, capsys):
    connected = {**CHECK, "state": "connected", "problems": []}
    connected["probes"] = [{"name": "refunds", "partitioned": False}]
    api.route("GET", "/connector/check", Reply(body=connected))
    assert main(["check", "--session", "s-1"]) == 0
    assert "Probes: refunds (not partitioned)" in capsys.readouterr().out


def test_run_chooses_probes(api, api_key, capsys):
    estimate = {**ESTIMATE, "probes": ["refunds"], "execution": "sequential, because ..."}
    api.route("POST", "/dev_sessions/s-1/runs", Reply(body=estimate))
    base = ["run", "--session", "s-1", "--test-set", "ts", "--function", "handle", "--dry-run"]
    assert main([*base, "--probe", "refunds"]) == 0
    assert main([*base, "--no-probes"]) == 0
    first, second = api.calls("POST", "/dev_sessions/s-1/runs")
    assert first.json["probes"] == ["refunds"] and second.json["probes"] == []
    assert "Probes: refunds; runs sequential" in capsys.readouterr().out


def test_summary_shows_effects_and_probe_failures(api, api_key, capsys):
    summary = {
        **DONE,
        "effects": [{"probe": "refunds", "tests_changed": 2, "keys_changed": 3}],
        "warnings": [
            {
                "code": "probe_failed",
                "probe": "refunds",
                "count": 1,
                "error": "ConnectionError: gone",
                "fix": "Keep the agent running.",
            }
        ],
    }
    api.route("GET", "/test_runs/r-1/summary", Reply(body=summary))
    assert main(["summary", "r-1"]) == 0
    out = capsys.readouterr().out
    assert "Effects of refunds: 3 changes in 2 conversations" in out
    assert "probe_failed refunds (1 tests): ConnectionError: gone" in out


def test_summary_shows_a_warning_that_names_no_probe(api, api_key, capsys):
    # agent_steps_missing has no probe; reading one crashed `rhesis run --wait` (KeyError).
    warning = {"code": "agent_steps_missing", "count": 6, "fix": "Trace the agent's steps."}
    api.route("GET", "/test_runs/r-1/summary", Reply(body={**DONE, "warnings": [warning]}))
    assert main(["summary", "r-1"]) == 0
    assert "Warning agent_steps_missing: Trace the agent's steps." in capsys.readouterr().out
