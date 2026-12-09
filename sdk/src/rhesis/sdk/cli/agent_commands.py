"""`rhesis check`, `rhesis run` and `rhesis summary`: the check_agent, run_agent and
get_run_summary tools from a shell. `--json` prints the tool's JSON."""

from __future__ import annotations

import argparse
import time
from typing import Any
from urllib.parse import urlencode

from rhesis.sdk.cli.common import (
    SESSION_HEADER,
    Api,
    CliError,
    api_parent,
    output,
    session_parent,
)

POLL_SECONDS = 5
RUNNING = ("queued", "progress")


def session_headers(api: Api, given: str | None, required: bool = False) -> dict[str, str]:
    session_id = given or api.settings.session_id
    if not session_id and required:
        raise CliError("No session given and none stored.", 'Run `rhesis session start "..."`.')
    return {SESSION_HEADER: session_id} if session_id else {}


def _problem_lines(problems: list[dict[str, Any]]) -> list[str]:
    lines = []
    for problem in problems:
        lines.append(f"Problem: {problem.get('message')}")
        if problem.get("fix"):
            lines.append(f"Fix: {problem['fix']}")
    return lines


def cmd_check(args: argparse.Namespace) -> None:
    api = Api()
    # Without --environment the session's checkout environment is used.
    query = {"environment": args.environment} if args.environment else {}
    if args.function:
        query["function"] = args.function
    result = api.request(
        "GET", f"/connector/check?{urlencode(query)}", headers=session_headers(api, args.session)
    )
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
        *_problem_lines(result.get("problems") or []),
    )


def _estimate_lines(estimate: dict[str, Any]) -> list[str]:
    cost = estimate.get("cost_usd") or {}
    minutes = estimate.get("minutes") or {}
    budget = estimate.get("budget") or {}
    left = budget.get("left_usd")
    return [
        f"{estimate.get('conversations')} conversations "
        f"({estimate.get('tests')} tests x {estimate.get('repeats')} repeats)",
        f"Cost: {cost.get('low')} to {cost.get('high')} USD; time: "
        f"{minutes.get('low')} to {minutes.get('high')} minutes ({estimate.get('basis')})",
        f"Budget left: {left} USD" if left is not None else "No budget set yet.",
        f"Probes: {', '.join(estimate.get('probes') or []) or 'none'}; "
        f"runs {estimate.get('execution')}",
    ]


def _summary_lines(summary: dict[str, Any]) -> list[str]:
    run = summary.get("run") or {}
    if run.get("status") in RUNNING:
        return [f"Run {run.get('id')}: {run.get('status')}, {run.get('done')} of {run.get('of')}"]
    lines = [f"Run {run.get('id')}: {run.get('status')}", summary.get("verdict", "")]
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


def _summary(api: Api, run_id: str, headers: dict[str, str]) -> dict[str, Any]:
    return api.request("GET", f"/test_runs/{run_id}/summary", headers=headers)


def _wait(api: Api, run_id: str, headers: dict[str, str]) -> dict[str, Any]:
    while True:
        summary = _summary(api, run_id, headers)
        if (summary.get("run") or {}).get("status") not in RUNNING:
            return summary
        time.sleep(POLL_SECONDS)


def cmd_run(args: argparse.Namespace) -> None:
    api = Api()
    session_id = args.session or api.settings.session_id
    headers = session_headers(api, session_id, required=True)
    body: dict[str, Any] = {
        "test_set_id": args.test_set,
        "repeats": args.repeats,
        "dry_run": args.dry_run,
    }
    body.update({"function": args.function} if args.function else {"endpoint_id": args.endpoint})
    if args.max_cost is not None:
        body["max_cost_usd"] = args.max_cost
    if args.tag:
        body["tests_tagged"] = args.tag
    if args.no_probes:
        body["probes"] = []
    elif args.probe:
        body["probes"] = args.probe
    result = api.request("POST", f"/dev_sessions/{session_id}/runs", body, headers=headers)
    if args.dry_run:
        output(args, result, *_estimate_lines(result))
        return
    if not args.wait:
        output(
            args,
            result,
            f"Started run {result.get('test_run_id')}.",
            *_estimate_lines(result.get("estimate") or {}),
            f"Open: {result.get('url')}",
        )
        return
    summary = _wait(api, result["test_run_id"], headers)
    output(args, summary, *_summary_lines(summary))


def cmd_summary(args: argparse.Namespace) -> None:
    api = Api()
    headers = session_headers(api, args.session)
    summary = _wait(api, args.run_id, headers) if args.wait else _summary(api, args.run_id, headers)
    output(args, summary, *_summary_lines(summary))


def register(sub: argparse._SubParsersAction) -> None:
    parents = [api_parent(), session_parent()]

    p = sub.add_parser("check", parents=parents, help="check that your agent is connected")
    p.add_argument("--function", help="the @endpoint function you will run")
    p.add_argument("--environment", help="default: this checkout's, from the session")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("run", parents=parents, help="run a test set on your local agent")
    p.add_argument("--test-set", required=True, help="test set id")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--function", help="the @endpoint function name")
    target.add_argument("--endpoint", help="an endpoint id instead")
    p.add_argument("--repeats", type=int, default=3, help="times each test plays (1 to 10)")
    p.add_argument("--dry-run", action="store_true", help="only the cost and time estimate")
    p.add_argument("--max-cost", type=float, help="refuse above this many USD")
    p.add_argument("--tag", action="append", default=[], help="run only tests with this tag")
    probes = p.add_mutually_exclusive_group()
    probes.add_argument(
        "--probe", action="append", default=[], help="read only this probe (default: all)"
    )
    probes.add_argument("--no-probes", action="store_true", help="read no probes")
    p.add_argument("--wait", action="store_true", help="wait and print the summary")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("summary", parents=parents, help="a run's summary")
    p.add_argument("run_id")
    p.add_argument("--wait", action="store_true", help="wait until the run ends")
    p.set_defaults(func=cmd_summary)
