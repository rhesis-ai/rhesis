"""`rhesis failures` and `rhesis trace`: the same routes as the MCP tools; and how a
comparison prints."""

import json

from rhesis.sdk.cli import main
from rhesis.sdk.cli.evidence_commands import comparison_lines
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
        {"test": "Refund G7", "trial": 0, "trace_id": "t" * 32, "span_id": "s" * 16},
    ],
}
COMPARISON = {
    "comparison_id": "c-1",
    "run": {"id": "r-2", "trials": 2},
    "baseline": {"id": "r-1", "kind": "previous", "trials": 2},
    "verdict": "not_distinguishable",
    "method": "Paired sign-flip test on per-test pass rates (8 matched tests).",
    "runs_needed": "Run the new code again with trials=6.",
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
    assert main(["failures", "r-1", "--json"]) == 0
    call = api.calls("GET", "/test_runs/r-1/failure_groups")[0]
    assert call.query == {"skip": "0"}
    assert json.loads(capsys.readouterr().out) == [GROUP]


def test_failures_by_key_prints_each_sample(api, api_key, capsys):
    one = {**GROUP, "samples": [{**GROUP["samples"][0], "reason": "delta is 2", "reply": "Done."}]}
    api.route("GET", "/test_runs/r-1/failure_groups", Reply(body=one))
    assert main(["failures", "r-1", "--key", "e0c2b4c9"]) == 0
    assert api.calls("GET", "/test_runs/r-1/failure_groups")[0].query == {
        "key": "e0c2b4c9",
        "skip": "0",
    }
    out = capsys.readouterr().out
    assert "e0c2b4c9  12 failures in 6 tests" in out
    assert "where: agent.py:42 handle" in out and "delta is 2" in out
    assert "    reply: Done." in out
    assert "Samples 1 to 1 of 12. For the next ones, add --skip 1." in out


def test_a_sample_without_a_span_names_only_its_trace(api, api_key, capsys):
    sample = {key: value for key, value in GROUP["samples"][0].items() if key != "span_id"}
    api.route("GET", "/test_runs/r-1/failure_groups", Reply(body=[{**GROUP, "samples": [sample]}]))
    assert main(["failures", "r-1"]) == 0
    assert "None" not in capsys.readouterr().out


def test_the_last_samples_of_a_group_promise_no_more(api, api_key, capsys):
    one = {**GROUP, "samples": GROUP["samples"] * 2}
    api.route("GET", "/test_runs/r-1/failure_groups", Reply(body=one))
    assert main(["failures", "r-1", "--key", "e0c2b4c9", "--skip", "10"]) == 0
    assert "--skip" not in capsys.readouterr().out


def test_a_full_page_of_groups_says_how_to_see_more(api, api_key, capsys):
    api.route("GET", "/test_runs/r-1/failure_groups", Reply(body=[GROUP] * 10))
    assert main(["failures", "r-1"]) == 0
    assert "10 groups shown. If there are more, --skip 10 lists them." in capsys.readouterr().out


def test_replies_print_the_verdict_and_the_reply(api, api_key, capsys):
    reply = {"test": "Refund G7", "trial": 0, "verdict": "pass", "reply": "Done.", "trace_id": "t"}
    errored = {"test": "Refund G8", "trial": 0}
    api.route("GET", "/test_runs/r-1/replies", Reply(body=[reply, errored] * 10))
    assert main(["replies", "r-1", "--skip", "20"]) == 0
    assert api.calls("GET", "/test_runs/r-1/replies")[0].query == {"skip": "20", "limit": "20"}
    out = capsys.readouterr().out
    assert "pass  Refund G7 (trial 0) trace t\n  Done." in out
    assert "error  Refund G8 (trial 0) trace none\n  (no reply)" in out
    assert "add --skip 40" in out and "None" not in out


def test_no_failures(api, api_key, capsys):
    api.route("GET", "/test_runs/r-1/failure_groups", Reply(body=[]))
    assert main(["failures", "r-1"]) == 0
    assert "No failures among the tests that finished." in capsys.readouterr().out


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


def test_a_comparison_prints_the_verdict_method_and_runs_needed():
    out = "\n".join(comparison_lines(COMPARISON)) + "\n"
    assert "Verdict: not_distinguishable against previous run r-1" in out
    assert "1.0 to 0.857 (noise +/- 0.143, p 0.5)" in out
    assert "Runs needed: Run the new code again with trials=6." in out
    assert "shares of trials, not of tests" in out
    once = comparison_lines({**COMPARISON, "run": {"trials": 1}, "baseline": {"trials": 1}})
    assert "shares of trials" not in "\n".join(once)
    assert "Agent cost per conversation: 0.002 to 0.001 USD: better" in out
    assert "Seconds per conversation: 0.38 to 0.52\n" in out


def test_a_cost_that_looks_the_same_gets_no_verdict():
    cost = {"before": 0.0002, "after": 0.0002, "verdict": "better"}
    out = "\n".join(comparison_lines({**COMPARISON, "cost_usd_per_conversation": cost}))
    assert "Agent cost per conversation: 0.0002 USD, as before" in out


def test_runs_without_a_common_test_show_no_numbers():
    out = "\n".join(comparison_lines({**COMPARISON, "tests_matched": 0}))
    assert "no test in common" in out and "on the old code and on the new code" in out
    assert "Verdict" not in out and " to 0" not in out


def test_an_undecided_comparison_says_it_is_no_evidence():
    text = "\n".join(comparison_lines({**COMPARISON, "tests_only_in_one": 5}))
    assert "no evidence that the change helped" in text.splitlines()[-1]
    assert (
        "5 tests ran in only one of the two runs, so this says nothing about them. Report" in text
    )
    decided = "\n".join(comparison_lines({**COMPARISON, "verdict": "better"}))
    assert "no evidence" not in decided and "only one of the two" not in decided


def test_a_comparison_says_what_goes_together_with_the_failures():
    explanation = {
        "differences": [{"what": "`find` was empty", "failing": "9 of 9", "passing": "0 of 9"}],
        "model": {
            "summary": "The agent cuts off the prefix.",
            "differences": [{"what": "No prefix", "failing": "8 of 9", "passing": "1 of 9"}],
        },
    }
    lines = comparison_lines({**COMPARISON, "explanation": explanation})
    start = lines.index("  What goes together with the failures:")
    assert lines[start + 1 : start + 4] == [
        "    The agent cuts off the prefix.",
        "    - `find` was empty: 9 of 9 failing trials, 0 of 9 passing trials of the same tests",
        "    - No prefix: 8 of 9 failing trials, 1 of 9 passing trials of the same tests",
    ]


def test_a_comparison_without_an_explanation_says_nothing_of_it():
    assert "goes together" not in "\n".join(comparison_lines(COMPARISON))
