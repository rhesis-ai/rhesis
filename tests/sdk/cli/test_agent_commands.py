"""`rhesis check`, `rhesis run` and `rhesis summary`: the development cycle on the CLI."""

import contextlib
import json

import pytest

from rhesis.sdk.cli import agent_commands, main
from rhesis.sdk.cli.common import CliError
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
STARTED = {
    "test_run_id": "r-1",
    "task_id": "t",
    "status": "queued",
    "test_set": {"id": "ts-1", "name": "Refunds"},
    "tests": 2,
    "probes": [],
    "execution": "parallel",
    "note": "With 2 tests, comparing this run with another can never show a change.",
}
COMPARED = {
    "verdict": "better",
    "baseline": {"id": "r-0", "kind": "previous", "trials": 3},
    "tests_matched": 2,
    "metrics": [
        {
            "name": "Refund policy",
            "before": 0.2,
            "after": 0.9,
            "noise": 0.3,
            "p": 0.03,
            "verdict": "better",
        }
    ],
    "method": "sign-flip",
    "url": "https://app.rhesis.ai/test-runs/r-1/compare?baseline=r-0",
}
DONE = {
    "run": {
        "id": "r-1",
        "status": "completed",
        "origin": "local",
        "tests": 2,
        "trials": 3,
        "minutes": 0.5,
        "cost_usd": 0.02,
    },
    "verdict": "5 of 6 conversations passed every check",
    "metrics": [{"name": "Refund policy", "passed": 5, "of": 6}],
    "errors": 0,
    "not_judged": 0,
    "url": "https://app.rhesis.ai/test-runs/r-1",
}


def test_check_prints_the_route_json_and_sends_the_checkout(api, api_key, capsys):
    api.route("GET", "/connector/check", Reply(body=CHECK))
    assert main(["check", "--function", "handle", "--json"]) == 0
    call = api.calls("GET", "/connector/check")[0]
    # No environment: the route uses this checkout's environment.
    assert call.query == {"function": "handle"}
    assert {k.lower() for k in call.headers} >= {"x-rhesis-checkout", "x-rhesis-branch"}
    assert json.loads(capsys.readouterr().out) == CHECK


def test_check_plain_output_gives_each_fix(api, api_key, capsys):
    api.route("GET", "/connector/check", Reply(body=CHECK))
    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert "State: not_connected" in out and "Fix: Start it." in out


def _finished(api, monkeypatch, compare=None):
    """A run that is queued, then progressing, then done; and its comparison answer."""
    monkeypatch.setattr(agent_commands, "POLL_SECONDS", 0)
    api.route("POST", "/dev_work/runs", Reply(body=STARTED))
    replies = iter([{"run": {"id": "r-1", "status": "progress", "done": 2, "of": 6}}, DONE])
    api.route("GET", "/test_runs/r-1/summary", lambda request: Reply(body=next(replies)))
    api.route("POST", "/test_runs/r-1/comparisons", compare or Reply(body=COMPARED))


def test_run_needs_no_ids_and_prints_the_verdict(api, api_key, capsys, monkeypatch):
    _finished(api, monkeypatch)

    assert main(["run"]) == 0

    # The test set and function are this branch's own; trials default to 3.
    assert api.calls("POST", "/dev_work/runs")[0].json == {"trials": 3}
    assert api.calls("POST", "/test_runs/r-1/comparisons")[0].json == {"baseline": "auto"}
    out = capsys.readouterr().out
    assert "Test set: Refunds (2 tests)" in out
    assert "can never show a change" in out
    assert "Run r-1: completed, 0.02 USD, 0.5 minutes" in out
    assert "Refund policy: 5 of 6" in out
    assert "Verdict: better against previous run r-0" in out
    assert len(api.calls("GET", "/test_runs/r-1/summary")) == 2


def test_run_says_how_far_it_is_while_it_waits(api, api_key, capsys, monkeypatch):
    """A coding agent stops a command that is silent for minutes, and never learns the result."""
    monkeypatch.setattr(agent_commands, "PROGRESS_SECONDS", 0)
    _finished(api, monkeypatch)

    assert main(["run", "--json"]) == 0

    captured = capsys.readouterr()
    assert captured.err == "Run r-1: progress, 2 of 6\n"
    assert json.loads(captured.out)["run"] == DONE["run"]


def test_a_run_ends_when_the_agent_it_started_crashes(api, api_key, capsys, monkeypatch, tmp_path):
    """The platform waits a while for a lost agent. Nothing brings this one back."""

    @contextlib.contextmanager
    def started(*_):
        yield True

    monkeypatch.setattr(agent_commands, "agent_for_a_run", started)
    monkeypatch.setattr(agent_commands, "wait_for_restart", lambda *_: None)
    monkeypatch.setattr(
        agent_commands, "crashed_during_a_run", lambda root: CliError("The agent exited with 139.")
    )
    _finished(api, monkeypatch)

    assert main(["run", "bot:ask"]) == 1

    assert "The agent exited with 139." in capsys.readouterr().err
    assert len(api.calls("GET", "/test_runs/r-1/summary")) == 1


def test_run_says_when_its_tests_are_too_easy(api, api_key, capsys, monkeypatch):
    none = Reply(404, {"detail": {"code": "no_baseline", "message": "No earlier run."}})
    passed = {**DONE, "metrics": [{"name": "Refund policy", "passed": 6, "of": 6}]}
    undecided = Reply(body={**COMPARED, "verdict": "not_distinguishable"})
    for summary, compare, weak in (
        (passed, undecided, True),
        (passed, None, False),  # Better: the tests did show an improvement.
        (DONE, none, False),
        ({**passed, "errors": 1}, none, False),
        ({**passed, "held_out": {"passed": 1, "of": 2, "tests": 1}}, none, False),
    ):
        _finished(api, monkeypatch, compare=compare)
        api.route("GET", "/test_runs/r-1/summary", Reply(body=summary))
        assert main(["run"]) == 0
        assert ("can't show any more improvement" in capsys.readouterr().out) is weak


def test_a_first_run_without_a_failure_asks_for_no_change(api, api_key, capsys, monkeypatch):
    none = Reply(404, {"detail": {"code": "no_baseline", "message": "No earlier run."}})
    _finished(api, monkeypatch, compare=none)
    passed = {**DONE, "metrics": [{"name": "Refund policy", "passed": 6, "of": 6}]}
    api.route("GET", "/test_runs/r-1/summary", Reply(body=passed))

    assert main(["run"]) == 0

    out = capsys.readouterr().out
    assert "this run shows no problem to fix" in out and "change the code" not in out


def test_a_plan_limit_says_what_ran_out(api, api_key, capsys):
    limit = {
        "error": "quota_exceeded",
        "resource": "model_tokens",
        "period_end": "2027-01-31",
        "message": "Your organization is at its model tokens limit for this period.",
    }
    api.route("POST", "/dev_work/runs", Reply(402, limit))

    assert main(["run"]) == 1

    err = capsys.readouterr().err
    assert "at its model tokens limit for this period. The limit resets on 2027-02-01." in err
    assert "Fix: Tell the developer" in err


def test_the_first_run_is_the_baseline(api, api_key, capsys, monkeypatch):
    none = Reply(
        404,
        {"detail": {"code": "no_baseline", "message": "No earlier run.", "fix": "Run again."}},
    )
    _finished(api, monkeypatch, compare=none)

    assert main(["run"]) == 0

    out = capsys.readouterr().out
    assert "this one is the baseline" in out and "`rhesis failures r-1`" in out


def test_a_run_that_fails_fails_the_command(api, api_key, monkeypatch, capsys):
    """Every conversation errored, so there is nothing to compare."""
    _finished(api, monkeypatch)
    failed = {**DONE, "run": {**DONE["run"], "status": "failed"}}
    api.route("GET", "/test_runs/r-1/summary", Reply(body=failed))
    for args in (["run"], ["run", "--fail-on", "worse"]):
        assert main(args) == agent_commands.RUN_FAILED
    assert "No comparison: the run did not complete." in capsys.readouterr().out


def test_fail_on_needs_a_comparison(api, api_key, monkeypatch):
    broken = Reply(500, {"detail": "Internal error"})
    _finished(api, monkeypatch, compare=broken)
    assert main(["run", "--fail-on", "worse"]) == agent_commands.RUN_FAILED
    _finished(api, monkeypatch, compare=broken)
    assert main(["run"]) == 0


def test_the_verdict_names_the_baselines_branch(api, api_key, monkeypatch, capsys):
    baseline = {**COMPARED["baseline"], "branch": "main"}
    _finished(api, monkeypatch, compare=Reply(body={**COMPARED, "baseline": baseline}))
    assert main(["run"]) == 0
    assert "against previous run r-0 on main (2 tests matched)" in capsys.readouterr().out


def test_run_passes_what_is_named(api, api_key, monkeypatch):
    _finished(api, monkeypatch)
    args = ["run", "--test-set", "ts", "--function", "handle"]

    assert main([*args, "--trials", "5"]) == 0

    assert api.calls("POST", "/dev_work/runs")[0].json == {
        "trials": 5,
        "test_set_id": "ts",
        "function": "handle",
    }


@pytest.mark.parametrize("flags, dev", [([], False), (["--dev"], True)])
def test_only_a_marked_run_is_a_development_run(api, api_key, monkeypatch, flags, dev):
    _finished(api, monkeypatch)

    assert main(["run", *flags]) == 0

    assert api.calls("POST", "/dev_work/runs")[0].json.get("dev", False) is dev


def test_a_run_can_start_the_agent_itself(api, api_key, monkeypatch, capsys):
    used = []

    @contextlib.contextmanager
    def agent(target, env_file, say):
        used.append((target, env_file))
        yield True
        used.append("stopped")

    monkeypatch.setattr(agent_commands, "agent_for_a_run", agent)
    _finished(api, monkeypatch)

    assert main(["run", "bot.graph:handle"]) == 0

    assert used == [("bot.graph:handle", ".env"), "stopped"]
    assert api.calls("POST", "/dev_work/runs")[0].json["function"] == "handle"
    assert "also stops the agent" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args, said",
    [
        (["refunds"], "--test-set"),
        (["bot:handle", "--no-wait"], "rhesis serve bot:handle"),
        (["bot:handle", "--function", "other"], "Two functions"),
    ],
)
def test_a_target_that_cannot_run_says_why(api, api_key, capsys, args, said):
    assert main(["run", *args]) == 1
    assert said in capsys.readouterr().err
    assert not api.calls("POST", "/dev_work/runs")


def test_fail_on_sets_the_exit_code(api, api_key, monkeypatch):
    _finished(api, monkeypatch)
    assert main(["run", "--fail-on", "worse"]) == 0
    _finished(api, monkeypatch, compare=Reply(body={**COMPARED, "verdict": "not_distinguishable"}))
    assert main(["run", "--fail-on", "not-better"]) == agent_commands.VERDICT_REACHED


def test_a_worse_holdout_fails_the_run(api, api_key, monkeypatch, capsys):
    """Better on the tests the agent could see, worse on the others."""
    held_out = {"tests": 8, "before": 0.9, "after": 0.4, "noise": 0.3, "p": 0.01}

    def compared(verdict):
        return Reply(body={**COMPARED, "held_out": {**held_out, "verdict": verdict}})

    _finished(api, monkeypatch, compare=compared("worse"))
    assert main(["run", "--fail-on", "worse"]) == agent_commands.VERDICT_REACHED
    assert (
        "Held-out tests (8): 0.9 to 0.4 (noise +/- 0.3, p 0.01): worse" in capsys.readouterr().out
    )
    _finished(api, monkeypatch, compare=compared("too_few_tests"))
    assert main(["run", "--fail-on", "not-better"]) == 0


def test_the_holdout_is_one_total(api, api_key, capsys, monkeypatch):
    _finished(api, monkeypatch)
    api.route("POST", "/dev_work/runs", Reply(body={**STARTED, "tests": 30, "held_out": 8}))
    done = {**DONE, "held_out": {"tests": 8, "passed": 20, "of": 24}}
    api.route("GET", "/test_runs/r-1/summary", Reply(body=done))
    assert main(["run"]) == 0
    out = capsys.readouterr().out
    assert "Test set: Refunds (30 tests, 8 held out)" in out
    assert "Held out: 20 of 24 conversations passed (8 tests; which ones failed" in out


def test_run_no_wait_returns_at_once(api, api_key, capsys):
    api.route("POST", "/dev_work/runs", Reply(body={**STARTED, "url": "https://x/r-1"}))

    assert main(["run", "--no-wait"]) == 0

    assert api.calls("GET", "/test_runs/r-1/summary") == []
    assert "Started run r-1." in capsys.readouterr().out


def test_run_json_prints_the_summary_and_the_comparison(api, api_key, capsys, monkeypatch):
    _finished(api, monkeypatch)

    assert main(["run", "--json"]) == 0

    assert json.loads(capsys.readouterr().out) == {**DONE, "comparison": COMPARED}


NO_BASELINE = Reply(404, {"detail": {"code": "no_baseline", "message": "No earlier run."}})
FAILED = {**DONE, "run": {**DONE["run"], "status": "failed"}}


@pytest.mark.parametrize(
    "summary, compare, code",
    [
        (DONE, NO_BASELINE, "no_baseline"),
        (DONE, Reply(500, {"detail": "Internal error"}), "comparison_failed"),
        (FAILED, NO_BASELINE, "run_not_completed"),
    ],
)
def test_run_json_says_why_there_is_no_comparison(
    api, api_key, capsys, monkeypatch, summary, compare, code
):
    _finished(api, monkeypatch, compare=compare)
    api.route("GET", "/test_runs/r-1/summary", Reply(body=summary))

    main(["run", "--json"])

    answer = json.loads(capsys.readouterr().out)
    assert answer["comparison"] is None
    assert answer["not_compared"]["code"] == code and answer["not_compared"]["message"]


@pytest.mark.parametrize("ci", [True, False])
def test_ci_output_leaves_out_what_a_model_wrote(api, api_key, capsys, monkeypatch, ci):
    """CI logs can be public, and a model's words can quote the conversations."""
    monkeypatch.setenv("CI", "true") if ci else monkeypatch.delenv("CI", raising=False)
    counted = {"what": "`find` was not called", "failing": "6 of 6", "passing": "0 of 6"}
    model = {"summary": "It quotes Ada.", "differences": []}
    explained = {**COMPARED, "explanation": {"differences": [counted], "model": model}}
    for options in ([], ["--json"]):
        _finished(api, monkeypatch, compare=Reply(body=explained))
        assert main(["run", *options]) == 0
        out = capsys.readouterr().out
        assert "`find` was not called" in out
        assert ("It quotes Ada." in out) is not ci


@pytest.mark.parametrize("known", ["develop", None])
def test_a_run_can_ask_for_the_default_branch_as_its_baseline(api, api_key, monkeypatch, known):
    _finished(api, monkeypatch)
    monkeypatch.setattr(agent_commands, "default_branch", lambda root: known)

    assert main(["run", "--baseline", "default-branch"]) == 0

    [asked] = api.calls("POST", "/test_runs/r-1/comparisons")
    named = {"default_branch": known} if known else {}
    assert asked.json == {"baseline": "default_branch", **named}


def test_without_a_run_on_the_default_branch_it_says_to_make_one(api, api_key, capsys, monkeypatch):
    """This branch's run never becomes the baseline, so running again would not help."""
    _finished(api, monkeypatch, compare=NO_BASELINE)

    assert main(["run", "--baseline", "default-branch", "--fail-on", "worse"]) == 0

    out = capsys.readouterr().out
    assert "No earlier run on the default branch" in out and "this one is the baseline" not in out


@pytest.mark.parametrize(
    "answer",
    [
        Reply(404, {"detail": {"code": "run_not_found", "message": "No baseline run."}}),
        Reply(422, {"detail": [{"loc": ["body", "default_branch"], "msg": "Extra inputs"}]}),
    ],
)
def test_an_older_rhesis_says_it_does_not_know_the_option(
    api, api_key, capsys, monkeypatch, answer
):
    _finished(api, monkeypatch, compare=answer)
    args = ["run", "--baseline", "default-branch", "--fail-on", "worse"]
    assert main(args) == agent_commands.RUN_FAILED
    assert "too old for --baseline" in capsys.readouterr().out


def test_summary_splits_the_cost_into_the_agent_and_rhesis(api, api_key, capsys):
    run = {**DONE["run"], "cost_usd": 0.0196, "agent_cost_usd": 0.0098}
    api.route("GET", "/test_runs/r-1/summary", Reply(body={**DONE, "run": run}))
    assert main(["summary", "r-1"]) == 0
    assert "completed, 0.0196 USD (agent 0.0098, Rhesis 0.0098)" in capsys.readouterr().out


def test_an_unknown_agent_cost_is_not_shown_as_free(api, api_key, capsys):
    run = {**DONE["run"], "agent_cost_usd": 0.0}
    api.route("GET", "/test_runs/r-1/summary", Reply(body={**DONE, "run": run}))
    assert main(["summary", "r-1"]) == 0
    assert "0.02 USD for Rhesis (the agent's own cost is not in its traces)" in (
        capsys.readouterr().out
    )


def test_summary_plain(api, api_key, capsys):
    api.route("GET", "/test_runs/r-1/summary", Reply(body=DONE))
    assert main(["summary", "r-1"]) == 0
    out = capsys.readouterr().out
    assert "Refund policy: 5 of 6" in out and "/test-runs/r-1" in out


def test_check_lists_probes(api, api_key, capsys):
    connected = {**CHECK, "state": "connected", "problems": []}
    connected["probes"] = [{"name": "refunds", "partitioned": False}]
    api.route("GET", "/connector/check", Reply(body=connected))
    assert main(["check"]) == 0
    assert "Probes: refunds (not partitioned)" in capsys.readouterr().out


def test_run_chooses_probes(api, api_key, capsys):
    started = {**STARTED, "probes": ["refunds"], "execution": "sequential, because ..."}
    api.route("POST", "/dev_work/runs", Reply(body=started))
    assert main(["run", "--no-wait", "--probe", "refunds"]) == 0
    assert main(["run", "--no-wait", "--no-probes"]) == 0
    first, second = api.calls("POST", "/dev_work/runs")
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
    assert "probe_failed refunds (1 test): ConnectionError: gone" in out


def test_summary_shows_a_warning_that_names_no_probe(api, api_key, capsys):
    # agent_steps_missing has no probe; reading one crashed the summary (KeyError).
    warning = {"code": "agent_steps_missing", "count": 6, "fix": "Trace the agent's steps."}
    api.route("GET", "/test_runs/r-1/summary", Reply(body={**DONE, "warnings": [warning]}))
    assert main(["summary", "r-1"]) == 0
    assert "Warning agent_steps_missing: Trace the agent's steps." in capsys.readouterr().out


def test_the_summary_names_the_flaky_tests():
    mixed = {"count": 3, "tests": [{"test": "Where is my order?", "failed": 1, "of": 3}]}
    out = agent_commands._summary_lines({**DONE, "mixed_tests": mixed})

    assert "Flaky: Where is my order? failed in 1 of 3 trials" in out
    assert "Flaky: 2 more tests" in out


def test_the_summary_names_the_metrics_that_judged_nothing():
    """Otherwise a run where a check never ran reads as if everything was checked."""
    skipped = {"name": "Faithfulness", "count": 6, "reason": "No retrieved context."}
    metric = {"name": "Refund policy", "passed": 4, "of": 4, "not_applicable": 2}
    out = agent_commands._summary_lines({**DONE, "metrics": [metric], "never_applied": [skipped]})

    assert "  Refund policy: 4 of 4 (not applicable to 2 more)" in out
    assert (
        "  Faithfulness: not applicable to any of 6 conversations. No retrieved context."
    ) in out
