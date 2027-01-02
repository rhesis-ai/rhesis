"""``get_run_summary``: one run in under 1,500 tokens (contract 9.4), 1,650 with trials.

Progress while the run goes; when it ends, the code it ran on, per-metric pass counts, the
top failure groups, effects, errors and warnings, with a link.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any, Collection, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from rhesis.backend.app.config.settings import get_frontend_settings
from rhesis.backend.app.constants import RunOrigin, RunWarning
from rhesis.backend.app.crud.probe_read import failed_reads
from rhesis.backend.app.crud.telemetry import effect_totals
from rhesis.backend.app.crud.test_run import get_usage_statistics_for_runs
from rhesis.backend.app.crud.test_trials import is_mixed, result_outcome
from rhesis.backend.app.models.code_version import AgentSurface, CodeVersion
from rhesis.backend.app.models.test_result import TestResult
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.trace import Trace
from rhesis.backend.app.outcomes import Execution, Outcome, Verdict, outcome_of_trials
from rhesis.backend.app.services.dev_run.code_version import code_summary
from rhesis.backend.app.services.dev_run.failures import (
    clip,
    failure_groups,
    group_view,
    prune,
    run_status,
    test_labels,
)
from rhesis.backend.app.services.dev_run.finalize import (
    RHESIS_USAGE_KEY,
    WARNINGS_KEY,
    recorded_rhesis_cost,
)
from rhesis.backend.app.services.dev_run.holdout import held_out_tests
from rhesis.backend.app.services.metric_results import effective_verdict
from rhesis.backend.app.services.test_run import TERMINAL_RUN_STATUSES

MAX_METRICS = 8
MAX_GROUPS = 5
MAX_MIXED_TESTS = 3
# Shorter than list_failure_groups', and samples without the test's text (the compact
# trace names it), so five groups fit beside eight metrics.
GROUP_WHAT_CHARS = 100
_SURFACE_ID = 6
_WARNING_FIXES = {
    RunWarning.NO_CODE_VERSION: (
        "Runs record the code of an agent started in a git repository with a commit: commit "
        "once if there is none. Otherwise upgrade rhesis-sdk in the agent (run /rhesis-update "
        "in your coding agent)."
    ),
    RunWarning.CODE_CHANGED_DURING_RUN: (
        "Do not edit or restart the agent during a run; run again to measure one version."
    ),
    RunWarning.RHESIS_USAGE_MISSING: (
        "Rhesis-side cost was not recorded; cost_usd counts the agent only."
    ),
    RunWarning.AGENT_STEPS_MISSING: (
        "Only the @endpoint span arrived; trace the agent's own steps (dev-instrument.md)."
    ),
}
_PROBE_FIX = (
    "Keep the agent running during the run; the probe must return this test's state "
    "(read by ctx.tag) as a JSON object."
)
_ERROR_CHARS = 120
_REASON_CHARS = 250


def test_run_url(test_run_id) -> str:
    return f"{get_frontend_settings().url.rstrip('/')}/test-runs/{test_run_id}"


def run_url(test_run: TestRun) -> str:
    return test_run_url(test_run.id)


def _results(db: Session, test_run: TestRun) -> List[TestResult]:
    return (
        db.query(TestResult)
        .filter(TestResult.test_run_id == test_run.id, TestResult.deleted_at.is_(None))
        .order_by(TestResult.created_at, TestResult.id)
        .all()
    )


def _metric_counts(
    results: List[TestResult],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The pass counts of each metric that judged something, then the metrics that were not
    applicable wherever they were used, with one reason: a check that never ran must show."""
    passed: Dict[str, int] = defaultdict(int)
    judged: Dict[str, int] = defaultdict(int)
    skipped: Dict[str, List[str]] = defaultdict(list)
    for result in results:
        if result.execution != Execution.OK.value:
            continue
        for name, entry in ((result.test_metrics or {}).get("metrics") or {}).items():
            verdict = effective_verdict(entry) if isinstance(entry, dict) else None
            if verdict is not None:
                judged[name] += 1
                passed[name] += 1 if verdict else 0
            elif isinstance(entry, dict) and entry.get("not_applicable"):
                skipped[name].append(entry.get("reason") or "")
    rows = [
        prune(
            {
                "name": name,
                "passed": passed[name],
                "of": judged[name],
                "not_applicable": len(skipped.get(name, [])) or None,
            }
        )
        for name in judged
    ]
    never = [
        {"name": name, "count": len(reasons), "reason": clip(reasons[0], _REASON_CHARS) or ""}
        for name, reasons in sorted(skipped.items())
        if name not in judged
    ]
    return sorted(rows, key=lambda row: (row["passed"] / row["of"], row["name"])), never


def _costs(db: Session, test_run: TestRun) -> Tuple[Optional[float], Optional[float]]:
    """The run's whole cost and the agent's own share, the figure a run's page shows."""
    usage = get_usage_statistics_for_runs(db, [test_run.id], str(test_run.organization_id))
    agent = float(usage.get(str(test_run.id), {}).get("total_cost_usd") or 0.0)
    total = agent + recorded_rhesis_cost(test_run.attributes)
    return (round(total, 4), round(agent, 4)) if total else (None, None)


def run_seconds(attributes: Dict[str, Any]) -> Optional[float]:
    try:
        started = datetime.fromisoformat(attributes["started_at"])
        ended = datetime.fromisoformat(attributes["completed_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return max((ended - started).total_seconds(), 0.0)


def _minutes(attributes: Dict[str, Any]) -> Optional[float]:
    seconds = run_seconds(attributes)
    return round(seconds / 60, 1) if seconds is not None else None


def traces_without_steps(db: Session, test_run: TestRun) -> Tuple[int, int]:
    """(traces of the run that hold only their root span, all traces of the run)."""
    run_traces = select(Trace.trace_id).where(Trace.test_run_id == test_run.id).distinct()
    sizes = db.execute(
        select(Trace.trace_id, func.count())
        .where(Trace.trace_id.in_(run_traces))
        .group_by(Trace.trace_id)
    ).all()
    return sum(1 for _trace, spans in sizes if spans <= 1), len(sizes)


def _warnings(test_run: TestRun, results: List[TestResult]) -> List[Dict[str, Any]]:
    attributes = test_run.attributes or {}
    codes = [RunWarning(code) for code in attributes.get(WARNINGS_KEY, [])]
    if test_run.origin != RunOrigin.PLATFORM.value:
        if test_run.code_version_id is None:
            codes.append(RunWarning.NO_CODE_VERSION)
        if RHESIS_USAGE_KEY not in attributes:
            codes.append(RunWarning.RHESIS_USAGE_MISSING)
    return [
        {"code": code.value, "count": len(results), "fix": _WARNING_FIXES[code]}
        for code in dict.fromkeys(codes)
    ]


def _steps_warnings(db: Session, test_run: TestRun) -> List[Dict[str, Any]]:
    """``agent_steps_missing`` when every test's trace is only the @endpoint span."""
    if test_run.origin == RunOrigin.PLATFORM.value:
        return []
    bare, traced = traces_without_steps(db, test_run)
    if not traced or bare < traced:
        return []
    code = RunWarning.AGENT_STEPS_MISSING
    return [{"code": code.value, "count": bare, "fix": _WARNING_FIXES[code]}]


def _probe_warnings(
    db: Session, test_run: TestRun, hidden: Collection[str] = ()
) -> List[Dict[str, Any]]:
    """One ``probe_failed`` warning per probe with a failed read; the tests ran anyway."""
    return [
        {
            "code": RunWarning.PROBE_FAILED.value,
            "probe": row["probe"],
            "count": row["tests"],
            "error": (row["error"] or "")[:_ERROR_CHARS],
            "fix": _PROBE_FIX,
        }
        for row in failed_reads(db, test_run.id, hidden)
    ]


def _effects(db: Session, test_run: TestRun, hidden: Collection[str] = ()) -> List[Dict[str, Any]]:
    return [
        {"probe": probe, "tests_changed": tests, "keys_changed": changes}
        for probe, tests, changes in effect_totals(db, test_run.id, hidden)
    ]


def _code(db: Session, test_run: TestRun) -> Optional[Dict[str, Any]]:
    code_version_id = test_run.code_version_id
    code = code_summary(db.get(CodeVersion, code_version_id) if code_version_id else None)
    if code is None:
        return None
    surface = db.get(AgentSurface, test_run.surface_id) if test_run.surface_id else None
    if surface is not None:
        code["surface"] = surface.fingerprint[:_SURFACE_ID]
    return code


def _failures(db: Session, test_run: TestRun) -> Tuple[List[Dict[str, Any]], Optional[int]]:
    groups = failure_groups(db, test_run)
    shown = groups[:MAX_GROUPS]
    more = len(groups) - MAX_GROUPS if len(groups) > MAX_GROUPS else None
    views = [group_view(group, None, samples=1, what_chars=GROUP_WHAT_CHARS) for group in shown]
    return views, more


def _trials_by_test(results: List[TestResult]) -> Dict[Any, List[Outcome]]:
    """Each test's outcome per trial; empty when no test played several times."""
    trials: Dict[Any, Dict[int, Outcome]] = defaultdict(dict)
    for r in results:
        trials[r.test_id][r.trial_index] = result_outcome(r.execution, r.verdict)
    if all(len(outcomes) < 2 for outcomes in trials.values()):
        return {}
    return {test_id: list(outcomes.values()) for test_id, outcomes in trials.items()}


def _mixed_tests(db: Session, results: List[TestResult]) -> Optional[Dict[str, Any]]:
    """The flaky tests, which passed in some trials and failed in others."""
    trials = _trials_by_test(results)
    if not trials:
        return None
    mixed = {test_id: outcomes for test_id, outcomes in trials.items() if is_mixed(outcomes)}
    shown = list(mixed)[:MAX_MIXED_TESTS]
    labels = test_labels(db, map(str, shown))
    tests = [
        {
            "test": labels.get(str(test_id), str(test_id)),
            "failed": mixed[test_id].count(Outcome.FAIL),
            "of": len(mixed[test_id]),
        }
        for test_id in shown
    ]
    return prune({"count": len(mixed), "tests": tests}, empty=True)


def _tests_line(results: List[TestResult]) -> Optional[str]:
    """How many tests passed, when the run played tests several times."""
    played = _trials_by_test(results).values()
    if not played:
        return None
    settled = [outcome_of_trials(outcomes) for outcomes in played]
    every = [outcome for outcomes in played for outcome in outcomes]
    return (
        f"{settled.count(Outcome.PASS)} of {len(settled)} tests passed every check "
        f"({every.count(Outcome.PASS)} of {len(every)} trials)"
    )


def _verdict(results: List[TestResult]) -> str:
    """How many tests or conversations passed every check; when none was judged, why not."""
    if any(r.verdict in (Verdict.PASS.value, Verdict.FAIL.value) for r in results):
        if line := _tests_line(results):
            return line
        passed = sum(1 for r in results if r.verdict == Verdict.PASS.value)
        return f"{passed} of {len(results)} conversations passed every check"
    if not results:
        return "Nothing was judged: the run has no results."
    errors = sum(1 for r in results if r.execution == Execution.ERROR.value)
    no_metrics = sum(
        1
        for r in results
        if r.execution != Execution.ERROR.value and (r.test_metrics or {}).get("no_metrics_applied")
    )
    rest = len(results) - errors - no_metrics
    reasons = [
        f"{errors} errored" if errors else None,
        f"{no_metrics} had no metric to judge them" if no_metrics else None,
        f"{rest} got only not applicable or inconclusive results" if rest else None,
    ]
    line = f"Nothing was judged: of {len(results)} conversations, "
    line += ", ".join(r for r in reasons if r) + "."
    if no_metrics:
        line += " Add metrics to the test set and run again."
    return line


def _held_out(results: List[TestResult]) -> Optional[Dict[str, int]]:
    """The held-out tests as one total: which failed, and on what, is not for a coding agent."""
    if not results:
        return None
    passed = sum(1 for r in results if r.verdict == Verdict.PASS.value)
    return {"tests": len({r.test_id for r in results}), "passed": passed, "of": len(results)}


def run_summary(db: Session, test_run: TestRun, failures: bool = True) -> Dict[str, Any]:
    """``failures=False`` leaves the failure groups out, for a caller that lists its own."""
    attributes = test_run.attributes or {}
    status = run_status(test_run)
    results = _results(db, test_run)
    if status not in TERMINAL_RUN_STATUSES:
        return {
            "run": {
                "id": str(test_run.id),
                "status": status.lower(),
                "done": len(results),
                "of": attributes.get("total_tests", 0),
            },
            "url": run_url(test_run),
        }
    hidden = held_out_tests(db, [test_run])
    held_out = [r for r in results if str(r.test_id) in hidden]
    seen = [r for r in results if str(r.test_id) not in hidden]
    metrics, never_applied = _metric_counts(seen)
    groups, more_groups = _failures(db, test_run) if failures else (None, None)
    cost, agent_cost = _costs(db, test_run)
    run = prune(
        {
            "id": str(test_run.id),
            "status": status.lower(),
            "origin": test_run.origin,
            "code": _code(db, test_run),
            "tests": attributes.get("tests") or len({r.test_id for r in results}),
            "trials": attributes.get("trials", 1),
            "minutes": _minutes(attributes),
            "cost_usd": cost,
            "agent_cost_usd": agent_cost,
        }
    )
    summary = {
        "run": run,
        "verdict": _verdict(seen),
        "mixed_tests": _mixed_tests(db, seen),
        "held_out": _held_out(held_out),
        "metrics": metrics[:MAX_METRICS],
        "more_metrics": len(metrics) - MAX_METRICS if len(metrics) > MAX_METRICS else None,
        "never_applied": never_applied,
        "failures": groups,
        "more_groups": more_groups,
        "effects": _effects(db, test_run, hidden),
        "errors": sum(1 for r in seen if r.execution == Execution.ERROR.value),
        "not_judged": sum(1 for r in seen if r.verdict == Verdict.INCONCLUSIVE.value),
        "warnings": _warnings(test_run, results)
        + _steps_warnings(db, test_run)
        + _probe_warnings(db, test_run, hidden),
        "url": run_url(test_run),
    }
    return prune(summary, empty=True)
