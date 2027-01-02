"""`rhesis check`, `rhesis run`, `rhesis summary` and `rhesis discard`: the development
cycle. `--json` prints the JSON answer. Each call says which checkout and branch it is from,
so Rhesis groups the work, and `rhesis run` takes the repository's test set file, else this
branch's test set, and the function when none is named."""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from rhesis.sdk.cli.common import (
    Api,
    CliError,
    api_parent,
    counted,
    output,
    print_lines,
    problem_lines,
)
from rhesis.sdk.cli.evidence_commands import comparison_lines
from rhesis.sdk.cli.pull_command import LIST_THEM, test_set_named
from rhesis.sdk.cli.serve_command import (
    agent_for_a_run,
    as_module,
    crashed_during_a_run,
    wait_for_restart,
    wait_until_connected,
)
from rhesis.sdk.cli.sync_command import (
    TEST_SETS_DIR,
    file_to_run,
    left_over_lines,
    run_versions,
    sync_files,
    synced_line,
    test_set_files,
)
from rhesis.sdk.entities.test_run import RunStatus
from rhesis.sdk.work_context import default_branch

POLL_SECONDS = 5
#: Coding agents stop a command that prints nothing for a few minutes.
PROGRESS_SECONDS = 30
#: Exit code when the run didn't complete, or --fail-on has no comparison to judge.
RUN_FAILED = 1
#: Exit code when the verdict named by --fail-on was reached, for CI.
VERDICT_REACHED = 2
FAIL_ON = {
    "worse": {"worse"},
    "not-better": {"worse", "not_distinguishable", "too_few_tests"},
}
#: A run summary's status is the run's status in lower case.
RUNNING = frozenset(s.value.lower() for s in (RunStatus.QUEUED, RunStatus.PROGRESS))
COMPLETED = RunStatus.COMPLETED.value.lower()
#: What `--baseline` takes, as the comparison route names it.
BASELINES = {"previous": "auto", "default-branch": "default_branch"}
#: Rhesis's answer when no earlier run on this branch can be the baseline.
NO_BASELINE = "no_baseline"
RUN_NOT_FOUND = "run_not_found"
TEST_SET_NOT_FOUND = "test_set_not_found"
DECIDED = {"better", "worse"}
#: What to do after a first run, which has nothing to compare with. Coding agents do what the last
#: line says, so it must not ask for a change when no problem was found or a fix not asked for.
NO_PROBLEM_SHOWN = (
    "Every test passed, so this run shows no problem to fix. It is the baseline for a later "
    "change. To find a problem that was reported, add tests with a goal, where the user insists "
    "for several messages. If they pass too, report that and leave the agent as it is."
)
BASELINE = (
    "No earlier run on other code to compare with: this one is the baseline. Read what failed "
    "first: `rhesis failures {run_id}`. If you were asked to fix it, change the code and run the "
    "same tests again. If you were asked how good the agent is, report this and leave the code as "
    "it is."
)
NO_DEFAULT_BRANCH_RUN = (
    "No earlier run on the default branch to compare with. Branches are compared with the newest "
    "run there that was not started with --dev, so run these tests on it after each merge."
)
NOTHING_TO_IMPROVE = (
    "Every test passed, so these tests can't show any more improvement. Add tests "
    "where the agent could fail, such as a retry or an id that doesn't exist."
)


def _agent_down(error: CliError) -> dict[str, Any]:
    return {"code": "agent_down", "message": error.message, "fix": error.fix}


def _other_problems(result: dict[str, Any]) -> list[Any]:
    """Without the server's advice to start an agent that `rhesis serve` already runs."""
    return [p for p in result.get("problems") or [] if p.get("code") != "no_connection"]


def _traces_line(traces: dict[str, Any]) -> str:
    if traces.get("arriving"):
        return "Traces: arriving"
    if traces.get("last_seen_s") is None:
        return "Traces: none yet, they come with the first run"
    return "Traces: none recently"


def cmd_check(args: argparse.Namespace) -> None:
    api = Api()
    # The route checks this checkout's environment.
    query = {"function": args.function} if args.function else {}
    root = Path(api.settings.repo_root)
    down = wait_until_connected(api, root, args.function, lambda line: print(line, file=sys.stderr))
    result = api.request("GET", f"/connector/check?{urlencode(query)}")
    if down is not None:
        result["problems"] = [_agent_down(down), *_other_problems(result)]
    functions = ", ".join(
        f"{f['name']} ({'connected' if f.get('connected') else 'not connected'})"
        for f in result.get("functions", [])
    )
    probes = ", ".join(
        f"{p['name']}{'' if p.get('partitioned') else ' (not partitioned)'}"
        for p in result.get("probes", [])
    )
    traces = result.get("traces") or {}
    code = result.get("code") or {}
    instance = result.get("instance") or {}
    output(
        args,
        result,
        f"State: {result.get('state')}",
        f"Functions: {functions}" if functions else None,
        f"Probes: {probes}" if probes else None,
        _traces_line(traces),
        f"Code: {code.get('sha')}, "
        f"{counted(code.get('dirty_count') or len(code.get('dirty') or []), 'changed file')}"
        if code
        else None,
        f"Models ready: {'yes' if instance.get('model_ready') else 'no'}",
        *problem_lines(result.get("problems") or []),
    )


def _started_lines(result: dict[str, Any]) -> list[str]:
    test_set = result.get("test_set") or {}
    held_out = f", {result['held_out']} held out" if result.get("held_out") else ""
    return [
        f"Started run {result.get('test_run_id')}.",
        f"Test set: {test_set.get('name')} ({counted(result.get('tests'), 'test')}{held_out})"
        if test_set
        else None,
        f"Probes: {', '.join(result.get('probes') or []) or 'none'}; "
        f"runs {result.get('execution')}",
        result.get("note"),
    ]


def _cost_text(run: dict[str, Any]) -> str | None:
    """The run's cost, split into the agent's own share (what its page shows) and Rhesis's."""
    cost, agent = run.get("cost_usd"), run.get("agent_cost_usd")
    if cost is None:
        return None
    if agent is None or agent == cost:
        return f"{cost} USD"
    if not agent:
        return f"{cost} USD for Rhesis (the agent's own cost is not in its traces)"
    return f"{cost} USD (agent {agent}, Rhesis {round(cost - agent, 4)})"


def _summary_lines(summary: dict[str, Any]) -> list[str]:
    run = summary.get("run") or {}
    if run.get("status") in RUNNING:
        return [f"Run {run.get('id')}: {run.get('status')}, {run.get('done')} of {run.get('of')}"]
    spent = [
        _cost_text(run),
        f"{run['minutes']} minutes" if run.get("minutes") is not None else None,
    ]
    spent_text = ", ".join(part for part in spent if part)
    lines = [
        f"Run {run.get('id')}: {run.get('status')}" + (f", {spent_text}" if spent_text else ""),
        summary.get("verdict", ""),
    ]
    if held_out := summary.get("held_out"):
        lines.append(
            f"Held out: {held_out['passed']} of {held_out['of']} conversations passed "
            f"({counted(held_out['tests'], 'test')}; which ones failed is not shown)"
        )
    mixed = summary.get("mixed_tests") or {}
    named = mixed.get("tests", [])
    for test in named:
        lines.append(f"Flaky: {test['test']} failed in {test['failed']} of {test['of']} trials")
    if (more := mixed.get("count", 0) - len(named)) > 0:
        lines.append(f"Flaky: {counted(more, 'more test')}")
    for metric in summary.get("metrics", []):
        skipped = metric.get("not_applicable")
        rest = f" (not applicable to {skipped} more)" if skipped else ""
        lines.append(f"  {metric['name']}: {metric['passed']} of {metric['of']}{rest}")
    for metric in summary.get("never_applied", []):
        lines.append(
            f"  {metric['name']}: not applicable to any of "
            f"{counted(metric['count'], 'conversation')}. {metric['reason']}"
        )
    for group in summary.get("failures", []):
        where = f" at {group['where']}" if group.get("where") else ""
        lines.append(
            f"Failure {group['key']}: {counted(group['count'], 'time')} in "
            f"{counted(group['tests'], 'test')}, "
            f"{group.get('metric') or group.get('kind')}: {group.get('what', '')}{where}"
        )
    for effect in summary.get("effects", []):
        lines.append(
            f"Effects of {effect['probe']}: {counted(effect['keys_changed'], 'change')} in "
            f"{counted(effect['tests_changed'], 'conversation')}"
        )
    for warning in summary.get("warnings", []):
        about = (
            f" {warning['probe']} ({counted(warning.get('count'), 'test')}): {warning.get('error')}"
            if warning.get("probe")
            else ""
        )
        lines.append(f"Warning {warning['code']}{about}: {warning.get('fix', '')}")
    lines.append(f"Open: {summary.get('url')}")
    return lines


def _summary(api: Api, run_id: str) -> dict[str, Any]:
    return api.request("GET", f"/test_runs/{run_id}/summary")


def _wait(api: Api, run_id: str, started_agent: bool = False) -> dict[str, Any]:
    """The summary once the run has ended. Progress goes to stderr, so ``--json`` stays JSON.
    Raises when the agent this command started crashed."""
    last_said = time.monotonic()
    while True:
        summary = _summary(api, run_id)
        if (summary.get("run") or {}).get("status") not in RUNNING:
            return summary
        if started_agent and (crashed := crashed_during_a_run(Path(api.settings.repo_root))):
            raise crashed
        if time.monotonic() - last_said >= PROGRESS_SECONDS:
            print(*_summary_lines(summary), file=sys.stderr, flush=True)
            last_said = time.monotonic()
        time.sleep(POLL_SECONDS)


def _compare(api: Api, run_id: str, baseline: str) -> tuple[list[str], dict[str, Any] | None]:
    """The comparison with an earlier run, or why there is none yet, and its result: empty when
    this run is the first, None when Rhesis could not compare."""
    asked = {"baseline": baseline}
    against_default = baseline == BASELINES["default-branch"]
    if against_default and (branch := default_branch(Path(api.settings.repo_root))):
        asked["default_branch"] = branch
    try:
        result = api.request("POST", f"/test_runs/{run_id}/comparisons", asked)
    except CliError as error:
        if error.code == NO_BASELINE:
            return [
                NO_DEFAULT_BRANCH_RUN if against_default else BASELINE.format(run_id=run_id)
            ], {}
        # A Rhesis that doesn't know the option refuses the request or takes it for a run's id.
        if against_default and (error.code == RUN_NOT_FOUND or error.status == 422):
            return ["No comparison: this Rhesis is too old for --baseline default-branch."], None
        return [f"No comparison: {error.message}"], None
    if os.environ.get("CI"):
        # CI logs can be public, and a model's words can quote the conversations.
        (result.get("explanation") or {}).pop("model", None)
    return comparison_lines(result), result


def _why_not_compared(
    completed: bool, comparison: dict[str, Any] | None, lines: list[str]
) -> dict[str, str]:
    """For ``--json``: a first run is fine, the others are problems."""
    if not completed:
        return {"code": "run_not_completed", "message": lines[0]}
    code = NO_BASELINE if comparison is not None else "comparison_failed"
    return {"code": code, "message": lines[0]}


def _all_passed(summary: dict[str, Any]) -> bool:
    metrics = summary.get("metrics") or []
    checked = bool(metrics) and not summary.get("errors") and not summary.get("not_judged")
    counts = [*metrics, *filter(None, [summary.get("held_out")])]
    return checked and all(c["passed"] == c["of"] for c in counts)


def _reached(fail_on: str, comparison: dict[str, Any]) -> bool:
    """Whether the comparison is one ``--fail-on`` names. Held-out tests count once they are
    worse: too few of them for a verdict is common, and no reason to fail."""
    held_out = (comparison.get("held_out") or {}).get("verdict")
    return comparison.get("verdict") in FAIL_ON[fail_on] or held_out == "worse"


def _exit_code(fail_on: str | None, completed: bool, comparison: dict[str, Any] | None) -> int:
    if not completed or (fail_on and comparison is None):
        return RUN_FAILED
    return VERDICT_REACHED if fail_on and _reached(fail_on, comparison or {}) else 0


def _test_set_to_run(api: Api, args: argparse.Namespace) -> dict[str, Any]:
    """The test set part of a run. When it is a file, every file is synced first and the run
    plays exactly what the sync saved."""
    files = test_set_files(api.settings)
    key = file_to_run(files, args.test_set)
    if key is None:
        return {"test_set_id": args.test_set} if args.test_set else {}
    synced = sync_files(api, files)
    if not args.json:
        lines = [synced_line(saved, api.branch) for saved in synced.values()]
        print("\n".join(lines + left_over_lines(api, synced.values())), flush=True)
    return run_versions(synced[key])


def _start(api: Api, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return api.request("POST", "/dev_work/runs", body)
    except CliError as error:
        if error.code != TEST_SET_NOT_FOUND:
            raise
    # Rhesis only looks for ids.
    wanted = body["test_set_id"]
    if found := test_set_named(api, wanted):
        return api.request("POST", "/dev_work/runs", {**body, "test_set_id": found["id"]})
    files = test_set_files(api.settings)
    raise CliError(
        f"No test set has the name or id {wanted!r}, in {TEST_SETS_DIR}/ or on Rhesis.",
        (f"The files are {', '.join(files)}. For one made on Rhesis: " if files else "")
        + LIST_THEM,
    )


def _check_target(args: argparse.Namespace) -> None:
    if args.target is None:
        return
    args.target = as_module(args.target)
    module, _, function = args.target.partition(":")
    if not module or not function:
        raise CliError(
            f"{args.target!r} is not module:function.",
            "Name the agent like `rhesis run package.module:function`. A test set goes in "
            "--test-set.",
        )
    if args.no_wait:
        raise CliError(
            "--no-wait would stop the agent before the run has ended.",
            f"Start it with `rhesis serve {args.target}`, then use `rhesis run --no-wait`.",
        )
    if args.function not in (None, function):
        raise CliError("Two functions are named.", "Leave out --function.")
    args.function = function


def cmd_run(args: argparse.Namespace) -> int:
    _check_target(args)
    say = (lambda line: None) if args.json else (lambda line: print(line, flush=True))
    with agent_for_a_run(args.target, args.env_file, say) as started_agent:
        return _run(args, say, started_agent)


def _run(args: argparse.Namespace, say: Callable[[str], None], started_agent: bool) -> int:
    api = Api()
    body: dict[str, Any] = {"trials": args.trials, **_test_set_to_run(api, args)}
    if args.dev:
        body["dev"] = True
    if args.function is not None:
        body["function"] = args.function
    if args.tag:
        body["tests_tagged"] = args.tag
    if args.no_probes:
        body["probes"] = []
    elif args.probe:
        body["probes"] = args.probe
    wait_for_restart(api, Path(api.settings.repo_root), args.function, say)
    result = _start(api, body)
    started = _started_lines(result)
    if args.no_wait:
        output(args, result, *started, f"Open: {result.get('url')}")
        return 0
    if not args.json:
        started.append(
            "Waiting for it. Stopping this command also stops the agent, and the run can't finish."
            if started_agent
            else "Waiting for it. If this command is stopped the run goes on, and "
            f"`rhesis summary {result['test_run_id']}` shows how it ended."
        )
        print("\n".join(line for line in started if line), flush=True)
    summary = _wait(api, result["test_run_id"], started_agent)
    completed = (summary.get("run") or {}).get("status") == COMPLETED
    lines: list[str] = ["No comparison: the run did not complete."]
    comparison: dict[str, Any] | None = None
    if completed:
        lines, comparison = _compare(api, result["test_run_id"], BASELINES[args.baseline])
        if _all_passed(summary) and comparison == {} and lines != [NO_DEFAULT_BRANCH_RUN]:
            lines = [NO_PROBLEM_SHOWN]
        elif _all_passed(summary) and (comparison or {}).get("verdict") not in DECIDED:
            lines.append(NOTHING_TO_IMPROVE)
    answer = {**summary, "comparison": comparison or None}
    if not comparison:
        answer["not_compared"] = _why_not_compared(completed, comparison, lines)
    output(args, answer, *_summary_lines(summary), *lines)
    return _exit_code(args.fail_on, completed, comparison)


def cmd_summary(args: argparse.Namespace) -> None:
    api = Api()
    summary = _summary(api, args.run_id)
    output(args, summary, *_summary_lines(summary))


def _counts(items: dict[str, int] | None) -> str:
    """`{"TestSet": 2, "Metric": 1}` as "2 test sets, 1 metric"."""
    parts = []
    for kind, count in (items or {}).items():
        name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", kind).lower()
        parts.append(counted(count, name))
    return ", ".join(parts)


def _kept_line(result: dict[str, Any]) -> str | None:
    kept = _counts(result.get("kept"))
    return f"Kept, because something outside this branch's work uses it: {kept}." if kept else None


def _at_a_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _confirm_discard(api: Api) -> bool:
    """Show a person what would go, and ask."""
    plan = api.request("POST", "/dev_work/discard/preview")
    going = _counts(plan.get("deleted"))
    if not going:
        print_lines(f"Nothing to discard on {plan.get('branch')}.", _kept_line(plan))
        return False
    print_lines(
        f"This moves what {plan.get('branch')} created on Rhesis to the recycle bin: {going}.",
        _kept_line(plan),
    )
    print("Your files stay as they are.")
    try:
        answer = input("Discard it? [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() in ("y", "yes"):
        return True
    print("Nothing was discarded.")
    return False


def cmd_discard(args: argparse.Namespace) -> None:
    api = Api()
    # Agents and CI have no terminal to answer in.
    asks = not args.json and _at_a_terminal()
    if asks and not _confirm_discard(api):
        return
    result = api.request("POST", "/dev_work/discard")
    branch, moved = result.get("branch"), _counts(result.get("deleted"))
    output(
        args,
        result,
        f"Moved what {branch} created on Rhesis to the recycle bin: {moved}."
        if moved
        else f"Nothing to discard on {branch}.",
        _kept_line(result),
        "Your files stay as they are." if moved else None,
    )


def register(sub: argparse._SubParsersAction) -> None:
    parents = [api_parent()]

    p = sub.add_parser("check", parents=parents, help="check that your agent is connected")
    p.add_argument("--function", help="the @endpoint function you will run")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser(
        "run",
        parents=parents,
        help="run a test set on your local agent, wait, and compare with the last run",
        description="Run a test set on your local agent, wait, and compare with this branch's "
        "last run on other code, or with what --baseline names. To compare two other "
        "runs, use `rhesis tool compare_runs`.",
    )
    p.add_argument(
        "target",
        nargs="?",
        help="the agent to start for this run and stop after it, as package.module:function "
        "(default: the one `rhesis serve` runs)",
    )
    p.add_argument("--env-file", default=".env", help="env file with the key (default .env)")
    p.add_argument(
        "--test-set",
        help=f"a file in {TEST_SETS_DIR}/ or the name in it, or the name or id of a test set on "
        "Rhesis (default: the only file, else this branch's own test set)",
    )
    p.add_argument("--function", help="the @endpoint function (default: the only one served)")
    p.add_argument("--trials", type=int, default=3, help="times each test plays (1 to 10)")
    p.add_argument("--tag", action="append", default=[], help="run only tests with this tag")
    probes = p.add_mutually_exclusive_group()
    probes.add_argument(
        "--probe", action="append", default=[], help="read only this probe (default: all)"
    )
    probes.add_argument("--no-probes", action="store_true", help="read no probes")
    p.add_argument(
        "--dev",
        action="store_true",
        help="mark it as a development run, which Insights leave out (default: a regular run)",
    )
    p.add_argument(
        "--baseline",
        choices=sorted(BASELINES),
        default="previous",
        help="what to compare with: this branch's previous run (default), or always the default "
        "branch's newest, as for a pull request",
    )
    waiting = p.add_mutually_exclusive_group()
    waiting.add_argument("--no-wait", action="store_true", help="start the run and return")
    waiting.add_argument(
        "--fail-on",
        choices=sorted(FAIL_ON),
        help=f"exit {VERDICT_REACHED} when the verdict is worse (or anything but better), for CI",
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("summary", parents=parents, help="a run's summary")
    p.add_argument("run_id")
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser(
        "discard",
        parents=parents,
        help="move what this branch created on Rhesis to the recycle bin; your files stay",
    )
    p.set_defaults(func=cmd_discard)
