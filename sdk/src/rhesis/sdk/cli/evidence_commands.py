"""`rhesis failures` and `rhesis trace`: the list_failure_groups and get_trace_compact tools
from a shell; `rhesis replies`; and how `rhesis run` prints a comparison. `--json` prints the
route's JSON."""

from __future__ import annotations

import argparse
from typing import Any
from urllib.parse import urlencode

from rhesis.sdk.cli.common import Api, CliError, api_parent, counted, output

#: Groups the route returns at a time, and samples when it returns one group.
PAGE_SIZE = 10
REPLIES_PAGE_SIZE = 20
NO_FAILURES = "No failures among the tests that finished. Held-out tests are not listed here."
#: The last line under a verdict that is easy to report as a win: what is read last is repeated.
UNDECIDED = {
    "not_distinguishable": "the difference could be noise",
    "too_few_tests": "there are too few tests to tell",
}


def _group_lines(group: dict[str, Any]) -> list[str]:
    about = group.get("metric") or group.get("kind")
    lines = [
        f"{group['key']}  {counted(group['count'], 'failure')} in "
        f"{counted(group['tests'], 'test')}  {about}"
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
        span = f" span {sample['span_id']}" if sample.get("span_id") else ""
        lines.append(
            f"  sample: {sample.get('test')} (trial {sample.get('trial')}) "
            f"trace {sample.get('trace_id')}{span}{reason}"
        )
        if sample.get("reply"):
            lines.append(f"    reply: {sample['reply']}")
    return lines


def cmd_failures(args: argparse.Namespace) -> None:
    api = Api()
    query = {"key": args.key} if args.key else {}
    query["skip"] = args.skip
    path = f"/test_runs/{args.run_id}/failure_groups?{urlencode(query)}"
    result = api.request("GET", path)
    groups = [result] if isinstance(result, dict) else result
    lines = [line for group in groups for line in _group_lines(group)]
    output(args, result, *(lines or [_nothing(args.skip)]), _more_line(args, result))


def _nothing(skip: int) -> str:
    return f"No failure groups after the first {skip}." if skip else NO_FAILURES


def _more_line(args: argparse.Namespace, result: Any) -> str | None:
    """How to see the rest, when there may be more than this page shows."""
    shown = result.get("samples") or [] if isinstance(result, dict) else result
    seen = args.skip + len(shown)
    if isinstance(result, dict):
        if not shown:
            return f"No samples after the first {args.skip}: the group has {result['count']}."
        if seen >= result["count"]:
            return None
        return (
            f"Samples {args.skip + 1} to {seen} of {result['count']}. "
            f"For the next ones, add --skip {seen}."
        )
    if len(shown) < PAGE_SIZE:
        return None
    return f"{len(shown)} groups shown. If there are more, --skip {seen} lists them."


def cmd_replies(args: argparse.Namespace) -> None:
    query = urlencode({"skip": args.skip, "limit": REPLIES_PAGE_SIZE})
    replies = Api().request("GET", f"/test_runs/{args.run_id}/replies?{query}")
    lines = [
        f"{r.get('verdict') or 'error'}  {r['test']} (trial {r['trial']}) "
        f"trace {r.get('trace_id') or 'none'}\n  {r.get('reply') or '(no reply)'}"
        for r in replies
    ]
    more = f"For the next ones, add --skip {args.skip + len(replies)}."
    output(
        args,
        replies,
        *(lines or ["No replies."]),
        more if len(replies) == REPLIES_PAGE_SIZE else None,
    )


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
    result = api.request("GET", path)
    output(args, result, result.get("text"))


def _explanation_lines(explanation: dict[str, Any]) -> list[str]:
    by_model = explanation.get("model") or {}
    found = [*explanation.get("differences", []), *by_model.get("differences", [])]
    lines = ["  What goes together with the failures:"] if found else []
    if by_model.get("summary"):
        lines.append(f"    {by_model['summary']}")
    lines += [
        f"    - {one['what']}: {one['failing']} failing trials, {one['passing']} passing trials of "
        "the same tests"
        for one in found
    ]
    if explanation.get("note"):
        lines.append(f"  {explanation['note']}")
    return lines


def comparison_lines(result: dict[str, Any]) -> list[str]:
    baseline = result.get("baseline") or {}
    if result.get("tests_matched") == 0:
        return [
            f"Not compared with {baseline.get('kind')} run {baseline.get('id')}: they have no test "
            "in common. A test that was edited since counts as a new one.",
            "  Nothing shows yet whether the agent changed. Run these same tests on the old code "
            "and on the new code.",
        ]
    branch = f" on {baseline['branch']}" if baseline.get("branch") else ""
    lines = [
        f"Verdict: {result.get('verdict')} against {baseline.get('kind')} run "
        f"{baseline.get('id')}{branch} ({counted(result.get('tests_matched'), 'test')} matched)"
    ]
    if max((result.get("run") or {}).get("trials", 1), baseline.get("trials", 1)) > 1:
        lines.append("  The rates below are shares of trials, not of tests.")
    if only_one := result.get("tests_only_in_one"):
        lines.append(
            f"  {counted(only_one, 'test')} ran in only one of the two runs, so this says nothing "
            "about them. Report which tests you changed, and why."
        )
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
    if held_out := result.get("held_out"):
        lines.append(
            f"  Held-out tests ({held_out['tests']}): {held_out['before']} to "
            f"{held_out['after']} (noise +/- {held_out['noise']}, p {held_out['p']}): "
            f"{held_out['verdict']}"
        )
    flipped = result.get("flipped") or {}
    for test in flipped.get("to_fail", []):
        lines.append(f"  Now failing: {test['test']} ({test['before']} to {test['after']})")
    lines += _explanation_lines(result.get("explanation") or {})
    if flipped.get("to_pass"):
        lines.append(f"  Now passing: {counted(flipped['to_pass'], 'test')}")
    cost = result.get("cost_usd_per_conversation")
    if cost and cost["before"] == cost["after"]:
        # They can differ by less than what is shown, and "0.0002 to 0.0002: better" says nothing.
        lines.append(f"  Agent cost per conversation: {cost['after']} USD, as before")
    elif cost:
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
    if reason := UNDECIDED.get(result.get("verdict")):
        lines.append(
            f"Conclusion: no evidence that the change helped, as {reason}. Report it that way, "
            "not as fixed."
        )
    return lines


def register(sub: argparse._SubParsersAction) -> None:
    parents = [api_parent()]

    p = sub.add_parser("failures", parents=parents, help="a run's failures grouped by cause")
    p.add_argument("run_id")
    p.add_argument("--key", help="one group, with 10 samples, their reasons and replies")
    p.add_argument("--skip", type=int, default=0, help="groups to skip, or samples with --key")
    p.set_defaults(func=cmd_failures)

    p = sub.add_parser(
        "replies", parents=parents, help="what the agent replied, without held-out tests"
    )
    p.add_argument("run_id")
    p.add_argument("--skip", type=int, default=0, help="replies to skip")
    p.set_defaults(func=cmd_replies)

    p = sub.add_parser("trace", parents=parents, help="one trace as compact numbered text")
    p.add_argument("trace_id")
    p.add_argument("--project", help="the trace's project id (default: the stored one)")
    p.add_argument("--span", help="only the turn holding this span id")
    p.add_argument("--turn", type=int, help="only this turn, from 1")
    p.add_argument("--max-tokens", type=int, default=4000, help="1000 to 12000")
    p.set_defaults(func=cmd_trace)
