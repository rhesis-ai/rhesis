"""`rhesis failures`, `rhesis trace` and `rhesis compare`: the list_failure_groups,
get_trace_compact and compare_runs tools from a shell. `--json` prints the tool's JSON."""

from __future__ import annotations

import argparse
from typing import Any
from urllib.parse import urlencode

from rhesis.sdk.cli.agent_commands import session_headers
from rhesis.sdk.cli.common import Api, CliError, api_parent, output, session_parent

#: Exit code when the verdict named by --fail-on was reached, for CI.
VERDICT_REACHED = 2
FAIL_ON = {
    "worse": {"worse"},
    "not-better": {"worse", "not_distinguishable", "too_few_tests"},
}


def _group_lines(group: dict[str, Any]) -> list[str]:
    about = group.get("metric") or group.get("kind")
    lines = [
        f"{group['key']}  {group['count']} failures in {group['tests']} tests  {about}"
        + (f" on {group['on']}" if group.get("on") else "")
    ]
    if group.get("error"):
        lines.append(f"  error: {group['error']}")
    if group.get("what"):
        lines.append(f"  what: {group['what']}")
    if group.get("where"):
        lines.append(f"  where: {group['where']}")
    samples = group.get("samples") or ([group["sample"]] if group.get("sample") else [])
    for sample in samples:
        reason = f"  {sample['reason']}" if sample.get("reason") else ""
        lines.append(
            f"  sample: {sample.get('test')} (repeat {sample.get('repeat')}) "
            f"trace {sample.get('trace_id')} span {sample.get('span_id')}{reason}"
        )
    return lines


def cmd_failures(args: argparse.Namespace) -> None:
    api = Api()
    query = {"key": args.key} if args.key else {"skip": args.skip}
    path = f"/test_runs/{args.run_id}/failure_groups?{urlencode(query)}"
    result = api.request("GET", path, headers=session_headers(api, args.session))
    groups = [result] if isinstance(result, dict) else result
    lines = [line for group in groups for line in _group_lines(group)]
    output(args, result, *(lines or ["No failures."]))


def cmd_trace(args: argparse.Namespace) -> None:
    api = Api()
    project_id = args.project or api.settings.project_id
    if not project_id:
        raise CliError("No project given and none stored.", "Pass --project <id>.")
    query: dict[str, Any] = {"project_id": project_id, "max_tokens": args.max_tokens}
    if args.span:
        query["focus_span_id"] = args.span
    if args.turn:
        query["turn"] = args.turn
    path = f"/telemetry/traces/{args.trace_id}/compact?{urlencode(query)}"
    result = api.request("GET", path, headers=session_headers(api, args.session))
    output(args, result, result.get("text"))


def _comparison_lines(result: dict[str, Any]) -> list[str]:
    baseline = result.get("baseline") or {}
    lines = [
        f"Verdict: {result.get('verdict')} against {baseline.get('kind')} run "
        f"{baseline.get('id')} ({result.get('tests_matched')} tests matched)"
    ]
    for metric in result.get("metrics", []):
        lines.append(
            f"  {metric['name']}: {metric['before']} to {metric['after']} "
            f"(noise +/- {metric['noise']}, p {metric['p']}): {metric['verdict']}"
        )
    for effect in result.get("effects", []):
        lines.append(
            f"  {effect['metric']}: {effect['failing_before']} to "
            f"{effect['failing_after']} failing effects"
        )
    flipped = result.get("flipped") or {}
    for test in flipped.get("to_fail", []):
        lines.append(f"  Now failing: {test['test']} ({test['before']} to {test['after']})")
    if flipped.get("to_pass"):
        lines.append(f"  Now passing: {flipped['to_pass']} tests")
    cost = result.get("cost_usd_per_conversation")
    if cost:
        lines.append(
            f"  Agent cost per conversation: {cost['before']} to {cost['after']} USD: "
            f"{cost['verdict']}"
        )
    seconds = result.get("seconds_per_conversation")
    if seconds:
        lines.append(f"  Seconds per conversation: {seconds['before']} to {seconds['after']}")
    lines.append(f"Method: {result.get('method')}")
    if result.get("runs_needed"):
        lines.append(f"Runs needed: {result['runs_needed']}")
    lines.append(f"Open: {result.get('url')}")
    return lines


def cmd_compare(args: argparse.Namespace) -> int:
    api = Api()
    body: dict[str, Any] = {"baseline": args.baseline}
    if args.metric:
        body["metric_ids"] = args.metric
    result = api.request(
        "POST",
        f"/test_runs/{args.run_id}/comparisons",
        body,
        headers=session_headers(api, args.session),
    )
    output(args, result, *_comparison_lines(result))
    if args.fail_on and result.get("verdict") in FAIL_ON[args.fail_on]:
        return VERDICT_REACHED
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    parents = [api_parent(), session_parent()]

    p = sub.add_parser("failures", parents=parents, help="a run's failures grouped by cause")
    p.add_argument("run_id")
    p.add_argument("--key", help="one group, with 10 samples and their reasons")
    p.add_argument("--skip", type=int, default=0, help="groups to skip, for the next page")
    p.set_defaults(func=cmd_failures)

    p = sub.add_parser("trace", parents=parents, help="one trace as compact numbered text")
    p.add_argument("trace_id")
    p.add_argument("--project", help="the trace's project id (default: the stored one)")
    p.add_argument("--span", help="only the turn holding this span id")
    p.add_argument("--turn", type=int, help="only this turn, from 1")
    p.add_argument("--max-tokens", type=int, default=4000, help="1000 to 12000")
    p.set_defaults(func=cmd_trace)

    p = sub.add_parser("compare", parents=parents, help="compare a run with a baseline")
    p.add_argument("run_id")
    p.add_argument("--baseline", default="auto", help="auto, merged, previous or a run id")
    p.add_argument("--metric", action="append", default=[], help="only this metric id")
    p.add_argument(
        "--fail-on",
        choices=sorted(FAIL_ON),
        help=f"exit {VERDICT_REACHED} when the verdict is worse (or anything but better)",
    )
    p.set_defaults(func=cmd_compare)
