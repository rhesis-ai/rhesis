"""`rhesis check`, `rhesis run`, `rhesis summary` and `rhesis discard`: the development
cycle. `--json` prints the JSON answer. Each call says which checkout and branch it is from,
so Rhesis groups the work, and `rhesis run` takes the repository's test set file, else this
branch's test set, and the function when none is named."""

from __future__ import annotations

import argparse
import re
import sys
import time
from http import HTTPStatus
from typing import Any
from urllib.parse import urlencode

from rhesis.sdk.cli.common import (
    Api,
    CliError,
    api_parent,
    output,
    print_lines,
    problem_lines,
)
from rhesis.sdk.cli.evidence_commands import comparison_lines
from rhesis.sdk.cli.sync_command import (
    TEST_SETS_DIR,
    file_to_run,
    run_versions,
    sync_files,
    synced_line,
    test_set_files,
)
from rhesis.sdk.entities.test_run import RunStatus

POLL_SECONDS = 5
#: Exit code when the verdict named by --fail-on was reached, for CI.
VERDICT_REACHED = 2
FAIL_ON = {
    "worse": {"worse"},
    "not-better": {"worse", "not_distinguishable", "too_few_tests"},
}
#: A run summary's status is the run's status in lower case.
RUNNING = frozenset(s.value.lower() for s in (RunStatus.QUEUED, RunStatus.PROGRESS))
COMPLETED = RunStatus.COMPLETED.value.lower()
#: Rhesis's answer when no earlier run on this branch can be the baseline.
NO_BASELINE = "no_baseline"


def cmd_check(args: argparse.Namespace) -> None:
    api = Api()
    # The route checks this checkout's environment.
    query = {"function": args.function} if args.function else {}
    result = api.request("GET", f"/connector/check?{urlencode(query)}")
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
        "Traces: arriving" if traces.get("arriving") else "Traces: none recently",
        f"Code: {code.get('sha')}, {code.get('dirty_count') or len(code.get('dirty') or [])} "
        "changed files"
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
        f"Test set: {test_set.get('name')} ({result.get('tests')} tests{held_out})"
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
            f"({held_out['tests']} tests; which ones failed is not shown)"
        )
    for metric in summary.get("metrics", []):
        lines.append(f"  {metric['name']}: {metric['passed']} of {metric['of']}")
    for group in summary.get("failures", []):
        where = f" at {group['where']}" if group.get("where") else ""
        lines.append(
            f"Failure {group['key']}: {group['count']} in {group['tests']} tests, "
            f"{group.get('metric') or group.get('kind')}: {group.get('what', '')}{where}"
        )
    for effect in summary.get("effects", []):
        lines.append(
            f"Effects of {effect['probe']}: {effect['keys_changed']} changes in "
            f"{effect['tests_changed']} conversations"
        )
    for warning in summary.get("warnings", []):
        about = (
            f" {warning['probe']} ({warning.get('count')} tests): {warning.get('error')}"
            if warning.get("probe")
            else ""
        )
        lines.append(f"Warning {warning['code']}{about}: {warning.get('fix', '')}")
    lines.append(f"Open: {summary.get('url')}")
    return lines


def _summary(api: Api, run_id: str) -> dict[str, Any]:
    return api.request("GET", f"/test_runs/{run_id}/summary")


def _wait(api: Api, run_id: str) -> dict[str, Any]:
    while True:
        summary = _summary(api, run_id)
        if (summary.get("run") or {}).get("status") not in RUNNING:
            return summary
        time.sleep(POLL_SECONDS)


def _compare(api: Api, run_id: str) -> tuple[list[str], dict[str, Any]]:
    """The comparison with this branch's previous run, or why there is none yet, and its
    result."""
    try:
        result = api.request("POST", f"/test_runs/{run_id}/comparisons", {"baseline": "auto"})
    except CliError as error:
        if error.code == NO_BASELINE:
            lines = ["First run on this branch: it is the baseline. Change the code and run again."]
            return lines, {}
        return [f"No comparison: {error.message}"], {}
    return comparison_lines(result), result


def _reached(fail_on: str, comparison: dict[str, Any]) -> bool:
    """Whether the comparison is one ``--fail-on`` names. Held-out tests count once they are
    worse: too few of them for a verdict is common, and no reason to fail."""
    held_out = (comparison.get("held_out") or {}).get("verdict")
    return comparison.get("verdict") in FAIL_ON[fail_on] or held_out == "worse"


def _test_set_to_run(api: Api, args: argparse.Namespace) -> dict[str, Any]:
    """The test set part of a run. When it is a file, every file is synced first and the run
    plays exactly what the sync saved."""
    files = test_set_files(api)
    key = file_to_run(files, args.test_set)
    if key is None:
        return {"test_set_id": args.test_set} if args.test_set else {}
    synced = sync_files(api, files)
    if not args.json:
        print("\n".join(synced_line(saved) for saved in synced.values()), flush=True)
    return run_versions(synced[key])


def cmd_run(args: argparse.Namespace) -> int:
    api = Api()
    body: dict[str, Any] = {"repeats": args.repeats, **_test_set_to_run(api, args)}
    if args.function is not None:
        body["function"] = args.function
    if args.tag:
        body["tests_tagged"] = args.tag
    if args.no_probes:
        body["probes"] = []
    elif args.probe:
        body["probes"] = args.probe
    result = api.request("POST", "/dev_work/runs", body)
    started = _started_lines(result)
    if args.no_wait:
        output(args, result, *started, f"Open: {result.get('url')}")
        return 0
    if not args.json:
        print("\n".join(line for line in started if line), flush=True)
    summary = _wait(api, result["test_run_id"])
    lines: list[str] = []
    comparison: dict[str, Any] = {}
    if (summary.get("run") or {}).get("status") == COMPLETED:
        lines, comparison = _compare(api, result["test_run_id"])
    output(args, summary, *_summary_lines(summary), *lines)
    if args.fail_on and _reached(args.fail_on, comparison):
        return VERDICT_REACHED
    return 0


def cmd_summary(args: argparse.Namespace) -> None:
    api = Api()
    summary = _summary(api, args.run_id)
    output(args, summary, *_summary_lines(summary))


def _counts(items: dict[str, int] | None) -> str:
    """`{"TestSet": 2, "Metric": 1}` as "2 test sets, 1 metric"."""
    parts = []
    for kind, count in (items or {}).items():
        name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", kind).lower()
        parts.append(f"{count} {name}{'' if count == 1 else 's'}")
    return ", ".join(parts)


def _kept_line(result: dict[str, Any]) -> str | None:
    kept = _counts(result.get("kept"))
    return f"Kept, because something outside this branch's work uses it: {kept}." if kept else None


def _at_a_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _confirm_discard(api: Api) -> bool:
    """Show a person what would go, and ask."""
    try:
        plan = api.request("POST", "/dev_work/discard/preview")
    except CliError as error:
        # Rhesis 0.24 can discard but not list what would go.
        if error.status != HTTPStatus.NOT_FOUND:
            raise
        print("This moves what this branch created on Rhesis to the recycle bin.")
    else:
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
    )
    p.add_argument(
        "--test-set",
        help=f"a file in {TEST_SETS_DIR}/ by name, or a test set id "
        "(default: the only file, else this branch's own test set)",
    )
    p.add_argument("--function", help="the @endpoint function (default: the only one served)")
    p.add_argument("--repeats", type=int, default=3, help="times each test plays (1 to 10)")
    p.add_argument("--tag", action="append", default=[], help="run only tests with this tag")
    probes = p.add_mutually_exclusive_group()
    probes.add_argument(
        "--probe", action="append", default=[], help="read only this probe (default: all)"
    )
    probes.add_argument("--no-probes", action="store_true", help="read no probes")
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
