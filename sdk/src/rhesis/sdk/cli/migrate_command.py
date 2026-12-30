"""`rhesis migrate`: copy a project to another Rhesis instance."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from rhesis.sdk.cli.migrate.api import Abort, Api, HttpError
from rhesis.sdk.cli.migrate.engine import Migration, Report
from rhesis.sdk.cli.migrate.snapshot import FORMAT_VERSION, summary, take_snapshot
from rhesis.sdk.cli.migrate.state import State
from rhesis.sdk.cli.migrate.steps import cases, config, experiments, project, sets
from rhesis.sdk.credentials import config_dir

DESCRIPTION = """Copy a Rhesis project to another Rhesis instance.

  snapshot  read the source project into a JSON file (the only command that reads the source)
  plan      dry run against the target: what would be created, updated or linked
  apply     write to the target; resumable and safe to run again
  verify    plan, then fail unless nothing is left to do and the counts match

API keys come from env only: RHESIS_SRC_API_KEY and RHESIS_DST_API_KEY. The target project
must already exist.
"""

STEPS: list[Callable[[Migration], None]] = [
    project.parameter_schema,
    experiments.experiments,
    experiments.environments,
    config.endpoints,
    project.sources,
    config.requirements,
    project.requirement_source_links,
    config.metrics,
    config.requirement_metric_links,
    config.topics_and_categories,
    cases.tests,
    sets.test_sets,
]


def env_key(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise Abort(f"set {name}")
    return value


def slug(url: str, project: str) -> str:
    return f"{urlparse(url).hostname or 'host'}-{project}"


def make_api(args: argparse.Namespace, side: str) -> Api:
    url, project = getattr(args, f"{side}_url"), getattr(args, f"{side}_project")
    key = env_key(f"RHESIS_{side.upper()}_API_KEY")
    return Api(url, key, project, read_rps=args.read_rps, write_rps=args.write_rps, label=side)


def load_snapshot(path: str) -> dict:
    try:
        snap = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Abort(f"can't read the snapshot {path}: {e}") from None
    # Snapshots from before format_version existed have the same shape as version 1.
    version = snap.get("format_version", 1)
    if version != FORMAT_VERSION:
        raise Abort(f"snapshot format {version} is not supported (expected {FORMAT_VERSION})")
    return snap


def run_migration(
    snap: dict,
    dst: Api,
    state: State,
    *,
    dry: bool,
    limit: int | None,
    prune: bool = False,
    log=print,
) -> Report:
    m = Migration(snap, dst, state, dry=dry, limit=limit, prune=prune, log=log)
    config.preflight(m)
    for step in STEPS:
        log(f"-- {step.__name__}")
        step(m)
    return m.report


def cmd_snapshot(args: argparse.Namespace) -> int:
    src = make_api(args, "src")
    snap = take_snapshot(src)
    out = Path(args.work_dir) / "snapshots" / slug(args.src_url, args.src_project)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(snap, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"  {summary(snap)}\n  reads={src.calls['read']}\nWrote {path}")
    return 0


def _sync(args: argparse.Namespace, dry: bool) -> tuple[Report, dict, Api]:
    snap = load_snapshot(args.snapshot)
    dst = make_api(args, "dst")
    state = State(
        Path(args.work_dir) / "state" / f"{slug(args.dst_url, args.dst_project)}.json", dry
    )
    if not dry:
        state.lock()
        state.data["src"] = snap["meta"]
        state.save()
    try:
        report = run_migration(snap, dst, state, dry=dry, limit=args.limit, prune=args.prune)
    finally:
        state.save()
        print(f"\nrequests: reads={dst.calls['read']} writes={dst.calls['write']}")
    print("\n" + report.render())
    if not dry:
        print(f"\nState: {state.path}")
    return report, snap, dst


def cmd_plan(args: argparse.Namespace) -> int:
    _sync(args, dry=True)
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    _sync(args, dry=False)
    return 0


COUNTED = (
    ("endpoints", "endpoint", "/endpoints/"),
    ("sources", "source", "/sources/"),
    ("requirements", "requirement", "/requirements/"),
    ("custom metrics", "metric", "/metrics/"),
    ("tests", "test", "/tests/"),
    ("test sets", "test set", "/test_sets/"),
    ("experiments", "experiment", "/projects/{project_id}/experiments"),
)


def count_table(report: Report, dst: Api) -> list[tuple[str, int, int]]:
    """What the plan says the target should hold, against what it holds.

    The expected side comes from the plan, not the snapshot: it already leaves out skipped SDK
    endpoints and counts org-level metrics that get copied into the project.
    """
    pf = dst.project_filter()
    rows = []
    for label, kind, path in COUNTED:
        expected = sum(
            report.rows.get(kind, {}).get(a, 0) for a in ("unchanged", "create", "update")
        )
        try:
            actual = dst.get_all(path.format(project_id=dst.project_id), **pf)
        except HttpError as e:
            if e.status != 404:
                raise
            continue  # a target without that API (older versions have no sources route)
        if kind == "endpoint":
            # SDK endpoints are skipped, and a connector may since have registered them here.
            actual = [e for e in actual if not config.is_sdk_endpoint(e)]
        # A sync makes these from their files; the plan leaves them out.
        actual = [row for row in actual if not row.get("kept_in_file")]
        rows.append((label, expected, len(actual)))
    return rows


def cmd_verify(args: argparse.Namespace) -> int:
    report, _snap, dst = _sync(args, dry=True)
    counts = count_table(report, dst)
    print(f"\n{'':<16}{'expected':>9}{'target':>8}")
    for name, s, d in counts:
        print(f"{name:<16}{s:>9}{d:>8}{'' if s == d else '   <-- differs'}")
    left = report.pending_work()
    if left or any(s != d for _, s, d in counts):
        print(f"\nVERIFY FAILED: {left} action(s) still pending, or the counts differ")
        return 1
    print("\nVERIFY OK: the target matches the snapshot")
    return 0


def positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return n


def _run(args: argparse.Namespace) -> int:
    # Snapshots hold test data: keep them from other users of this machine.
    Path(args.work_dir).mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        return args.step(args)
    except Abort as e:
        print(f"\nABORTED: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted. State is saved; run apply again to resume.", file=sys.stderr)
        return 130


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "migrate",
        help="copy a project to another Rhesis instance",
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--read-rps", type=float, default=5.0, help="max reads per second per host")
    p.add_argument("--write-rps", type=float, default=2.0, help="max writes per second")
    p.add_argument(
        "--work-dir",
        default=str(config_dir() / "migrate"),
        help="snapshots and state; they hold your test data (default: %(default)s)",
    )
    steps = p.add_subparsers(dest="cmd", required=True)

    s = steps.add_parser("snapshot", help="read the source project into a JSON file")
    s.add_argument("--src-url", required=True)
    s.add_argument("--src-project", required=True)
    s.set_defaults(func=_run, step=cmd_snapshot)

    for name, fn, text in (
        ("plan", cmd_plan, "dry run against the target"),
        ("apply", cmd_apply, "write to the target"),
        ("verify", cmd_verify, "check the target matches the snapshot"),
    ):
        c = steps.add_parser(name, help=text)
        c.add_argument("--snapshot", required=True)
        c.add_argument("--dst-url", required=True)
        c.add_argument("--dst-project", required=True)
        c.add_argument("--limit", type=positive_int, help="only the first N tests (trial runs)")
        c.add_argument(
            "--prune",
            action="store_true",
            help="also remove links, parameter fields and environments on the target that "
            "the source doesn't have",
        )
        c.set_defaults(func=_run, step=fn)
