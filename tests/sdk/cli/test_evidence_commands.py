"""`rhesis failures`, `rhesis trace` and `rhesis compare`: the same routes as the MCP tools."""

import json

from rhesis.sdk.cli import main
from rhesis.sdk.cli.evidence_commands import VERDICT_REACHED
from tests.sdk.cli.conftest import Reply

GROUP = {
    "key": "e0c2b4c9",
    "count": 12,
    "tests": 6,
    "metric": "At most one refund per order",
    "on": "effect refunds",
    "what": "orders/G7.refunds: (none) -> 2",
    "where": "agent.py:42 handle",
    "samples": [
        {"test": "Refund G7", "repeat": 0, "trace_id": "t" * 32, "span_id": "s" * 16},
    ],
}
COMPARISON = {
    "comparison_id": "c-1",
    "run": {"id": "r-2", "repeats": 2},
    "baseline": {"id": "r-1", "kind": "previous", "repeats": 2},
    "verdict": "not_distinguishable",
    "method": "Paired sign-flip test on per-test pass rates (8 matched tests).",
    "runs_needed": "Run the new code again with repeats=6.",
    "tests_matched": 8,
    "metrics": [
        {
            "name": "At most one refund per order",
            "tests": 7,
            "before": 1.0,
            "after": 0.857,
            "delta": -0.143,
            "noise": 0.143,
            "p": 0.5,
            "verdict": "not_distinguishable",
        }
    ],
    "effects": [
        {"metric": "At most one refund per order", "failing_before": 0, "failing_after": 2}
    ],
    "flipped": {"to_fail": [], "to_pass": 0},
    "cost_usd_per_conversation": {"before": 0.002, "after": 0.001, "verdict": "better"},
    "seconds_per_conversation": {"before": 0.38, "after": 0.52},
    "url": "http://localhost:3300/test-runs/r-2/compare?baseline=r-1",
}


def test_failures_prints_the_route_json(api, api_key, capsys):
    api.route("GET", "/test_runs/r-1/failure_groups", Reply(body=[GROUP]))
    assert main(["failures", "r-1", "--session", "s-1", "--json"]) == 0
    call = api.calls("GET", "/test_runs/r-1/failure_groups")[0]
    assert call.query == {"skip": "0"} and call.headers["x-rhesis-session"] == "s-1"
    assert json.loads(capsys.readouterr().out) == [GROUP]


def test_failures_by_key_prints_each_sample(api, api_key, capsys):
    one = {**GROUP, "samples": [{**GROUP["samples"][0], "reason": "delta is 2"}]}
    api.route("GET", "/test_runs/r-1/failure_groups", Reply(body=one))
    assert main(["failures", "r-1", "--key", "e0c2b4c9"]) == 0
    assert api.calls("GET", "/test_runs/r-1/failure_groups")[0].query == {"key": "e0c2b4c9"}
    out = capsys.readouterr().out
    assert "e0c2b4c9  12 failures in 6 tests" in out
    assert "where: agent.py:42 handle" in out and "delta is 2" in out


def test_no_failures(api, api_key, capsys):
    api.route("GET", "/test_runs/r-1/failure_groups", Reply(body=[]))
    assert main(["failures", "r-1"]) == 0
    assert "No failures." in capsys.readouterr().out


def test_trace_sends_the_stored_project_and_prints_the_text(api, api_key, capsys):
    body = {"trace_id": "t", "project_id": "p-1", "text": "[1] span handle", "span_ids": {}}
    api.route("GET", "/telemetry/traces/t/compact", Reply(body=body))
    assert main(["trace", "t", "--project", "p-1", "--span", "abc", "--turn", "2"]) == 0
    call = api.calls("GET", "/telemetry/traces/t/compact")[0]
    assert call.query == {
        "project_id": "p-1",
        "max_tokens": "4000",
        "focus_span_id": "abc",
        "turn": "2",
    }
    assert capsys.readouterr().out.strip() == "[1] span handle"


def test_compare_prints_the_verdict_method_and_runs_needed(api, api_key, capsys):
    api.route("POST", "/test_runs/r-2/comparisons", Reply(body=COMPARISON))
    assert main(["compare", "r-2"]) == 0
    assert api.calls("POST", "/test_runs/r-2/comparisons")[0].json == {"baseline": "auto"}
    out = capsys.readouterr().out
    assert "Verdict: not_distinguishable against previous run r-1" in out
    assert "1.0 to 0.857 (noise +/- 0.143, p 0.5)" in out
    assert "Runs needed: Run the new code again with repeats=6." in out
    assert "Agent cost per conversation: 0.002 to 0.001 USD: better" in out
    assert "Seconds per conversation: 0.38 to 0.52\n" in out


def test_compare_json_and_explicit_baseline(api, api_key, capsys):
    api.route("POST", "/test_runs/r-2/comparisons", Reply(body=COMPARISON))
    args = ["compare", "r-2", "--baseline", "r-1", "--metric", "m-1", "--json"]
    assert main(args) == 0
    sent = api.calls("POST", "/test_runs/r-2/comparisons")[0].json
    assert sent == {"baseline": "r-1", "metric_ids": ["m-1"]}
    assert json.loads(capsys.readouterr().out) == COMPARISON


def test_fail_on_sets_the_exit_code(api, api_key):
    api.route("POST", "/test_runs/r-2/comparisons", Reply(body=COMPARISON))
    assert main(["compare", "r-2", "--fail-on", "not-better"]) == VERDICT_REACHED
    assert main(["compare", "r-2", "--fail-on", "worse"]) == 0
