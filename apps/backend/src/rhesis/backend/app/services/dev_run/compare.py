"""``compare_runs``: is a run better or worse than its baseline, beyond the noise
(contract 10)?

Runs are paired by test. Each side's pass rate per test comes from its trials, so every
test weighs the same however many trials it had. Each metric gets an exact paired
sign-flip test, or on three to five tests an exact test on their trials. The overall verdict
judges all metrics together, and with several also the share of trials that passed every one.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    BaselineKind,
    ComparisonMethod,
    ComparisonVerdict,
    DevRunError,
    MetricResultLevel,
)
from rhesis.backend.app.crud.run_comparison import add_comparison, latest_comparison
from rhesis.backend.app.models.code_version import AgentSurface, CodeVersion
from rhesis.backend.app.models.run_comparison import RunComparison
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.user import User
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.services.dev_run import explain, explain_model, noise
from rhesis.backend.app.services.dev_run.baseline import baseline_branch, choose_baseline
from rhesis.backend.app.services.dev_run.code_version import code_summary
from rhesis.backend.app.services.dev_run.failures import clip, prune, test_labels
from rhesis.backend.app.services.dev_run.holdout import held_out_tests
from rhesis.backend.app.services.dev_run.summary import MAX_METRICS, run_url
from rhesis.backend.app.services.dev_work.errors import DevWorkProblem
from rhesis.backend.app.utils.user_model_utils import resolve_model, text_model_for
from rhesis.backend.jobs.enums import RunStatus
from rhesis.sdk.metrics.targets import TargetKind

logger = logging.getLogger(__name__)

MAX_FLIPPED = 3
MAX_EFFECTS = 3
FLIPPED_LABEL_CHARS = 40
_DECIMALS = 3
_P_DECIMALS = 4
_NOT_APPLICABLE = "not_applicable"
#: Listed beside the metrics when there are several: failures spread over them add up here.
EVERY_CHECK = "Passed every check"
EXPLANATION = "explanation"
#: Inside the explanation: what a model wrote. It can hold words from the conversations.
BY_MODEL = "model"
#: Stored beside an explanation and never shown: which results it is about.
_BASIS = "explanation_basis"
NO_MODEL_NOTE = (
    "No model could look at the differences. Check your evaluation model and quota, or try again."
)


@dataclass
class Side:
    """One run, read for comparing."""

    run: TestRun
    trials: int
    names: Dict[str, str] = field(default_factory=dict)
    # metric key -> test id -> [passed, judged]
    rates: Dict[str, Dict[str, List[int]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(lambda: [0, 0]))
    )
    effect_failing: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    # test id -> [passed, judged], over the metrics both runs share
    tests: Dict[str, List[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0]))
    # The same one by one: test id -> result id -> passed
    results: Dict[str, Dict[str, bool]] = field(default_factory=lambda: defaultdict(dict))
    seconds: Dict[str, List[float]] = field(default_factory=lambda: defaultdict(list))
    cost: Dict[str, List[float]] = field(default_factory=lambda: defaultdict(list))
    # test id -> metric key -> a failing span
    failing_samples: Dict[str, Dict[str, Tuple[str, Optional[str]]]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    # test id -> result id -> metric key -> passed, None without a verdict, or _NOT_APPLICABLE
    checks: Dict[str, Dict[str, Dict[str, Union[bool, str, None]]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(dict))
    )
    all_tests: Set[str] = field(default_factory=set)
    # Tests held out: only whether they passed is read, into ``held_out``, shaped like ``tests``.
    hidden: Set[str] = field(default_factory=set)
    held_out: Dict[str, List[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0]))


def _key(metric_id: Any, name: str) -> str:
    return str(metric_id) if metric_id else name


def _newest_results(side: Side):
    """The ids of the run's results, without those that a retried write replaced."""
    result = models.TestResult
    test = func.coalesce(result.test_id, result.id)
    return (
        select(result.id)
        .where(result.test_run_id == side.run.id, result.deleted_at.is_(None))
        .distinct(test, result.trial_index)
        .order_by(test, result.trial_index, result.created_at.desc(), result.id.desc())
    )


def _read_metrics(db: Session, side: Side) -> None:
    table, result = models.MetricResult, models.TestResult
    rows = db.execute(
        select(
            table.metric_id,
            table.metric_name,
            table.level,
            table.target,
            table.is_successful,
            table.not_applicable,
            table.trace_id,
            table.unit_span_id,
            result.test_id,
            result.id,
        )
        .join(result, and_(result.id == table.test_result_id, result.deleted_at.is_(None)))
        .where(
            table.test_run_id == side.run.id,
            table.deleted_at.is_(None),
            result.id.in_(_newest_results(side)),
        )
        .order_by(table.occurred_at, table.unit_index)
    ).all()
    for metric_id, name, level, target, ok, skipped, trace_id, span_id, test_id, result_id in rows:
        key, test = _key(metric_id, name), str(test_id)
        if level != MetricResultLevel.UNIT.value:
            # One that doesn't apply says nothing of the result, but the run did have it.
            side.checks[test][str(result_id)][key] = _NOT_APPLICABLE if skipped else ok
        if test in side.hidden:
            continue
        side.names.setdefault(key, name)
        failed = ok is False and not skipped
        if failed and trace_id:
            side.failing_samples[test].setdefault(key, (trace_id, span_id))
        if level == MetricResultLevel.UNIT.value:
            if failed and target == TargetKind.EFFECT.value:
                side.effect_failing[key] += 1
            continue
        if ok is None or skipped:
            continue
        counts = side.rates[key][test]
        counts[0] += 1 if ok else 0
        counts[1] += 1


def _read_results(db: Session, side: Side) -> Dict[str, str]:
    """Per-test verdicts and times; returns each result's test id, for costs."""
    result = models.TestResult
    rows = db.execute(
        select(
            result.id, result.test_id, result.verdict, result.execution, result.test_metrics
        ).where(result.id.in_(_newest_results(side)))
    ).all()
    test_of = {}
    for result_id, test_id, verdict, execution, metrics in rows:
        test = str(test_id)
        hidden = test in side.hidden
        if execution == Execution.OK.value and verdict in (Verdict.PASS.value, Verdict.FAIL.value):
            counts = (side.held_out if hidden else side.tests)[test]
            counts[0] += 1 if verdict == Verdict.PASS.value else 0
            counts[1] += 1
            if not hidden:
                side.results[test][str(result_id)] = verdict == Verdict.PASS.value
        if hidden:
            continue
        test_of[str(result_id)] = test
        side.all_tests.add(test)
        milliseconds = (metrics or {}).get("execution_time")
        if isinstance(milliseconds, (int, float)):
            side.seconds[test].append(milliseconds / 1000)
    return test_of


def _metrics_of(side: Side, test: str) -> Set[str]:
    return {key for metrics in side.checks.get(test, {}).values() for key in metrics}


def _passed_shared(side: Side, test: str, shared: Set[str]) -> Dict[str, bool]:
    """Whether each judged trial of a test passed the ``shared`` metrics, by the rule a
    result's own verdict follows (``outcomes.classify_metrics``)."""
    passed = {}
    for result_id, metrics in side.checks[test].items():
        verdicts = [ok for key, ok in metrics.items() if key in shared and ok != _NOT_APPLICABLE]
        if False in verdicts or (verdicts and None not in verdicts):
            passed[result_id] = False not in verdicts
    return passed


def _keep_shared_metrics(before: Side, after: Side) -> None:
    """Count a test as passed on the metrics both runs have. With one that only one of them
    has, a run would look better or worse for its checks, not its agent."""
    for test in set(before.checks) & set(after.checks):
        old, new = _metrics_of(before, test), _metrics_of(after, test)
        if old == new:
            continue  # the results' own verdicts, which a reviewer may have changed
        for side in (before, after):
            judged = side.held_out if test in side.hidden else side.tests
            passed = _passed_shared(side, test, old & new)
            if passed:
                judged[test] = [sum(passed.values()), len(passed)]
            else:
                judged.pop(test, None)
            if test not in side.hidden:
                side.results[test] = passed


def _read_costs(db: Session, side: Side, test_of: Dict[str, str]) -> None:
    """The agent's own model cost per conversation, from its traces' usage rows."""
    span, usage = models.Trace, models.TraceUsage
    traces = (
        select(span.trace_id, span.test_result_id)
        .where(span.test_run_id == side.run.id, span.test_result_id.isnot(None))
        .distinct()
        .subquery()
    )
    rows = db.execute(
        select(traces.c.test_result_id, func.sum(usage.total_cost_usd))
        .join(usage, usage.trace_id == traces.c.trace_id)
        .where(usage.test_run_id == side.run.id)
        .group_by(traces.c.test_result_id)
    ).all()
    for result_id, cost in rows:
        test = test_of.get(str(result_id))
        if test is not None and cost is not None:
            side.cost[test].append(float(cost))


def read_side(db: Session, run: TestRun, hidden: Set[str]) -> Side:
    trials = int((run.attributes or {}).get("trials") or 1)
    side = Side(run=run, trials=trials, hidden=hidden)
    _read_metrics(db, side)
    test_of = _read_results(db, side)
    _read_costs(db, side, test_of)
    return side


# --- Measuring ---------------------------------------------------------------------------


def _rate(counts: Sequence[int]) -> float:
    return counts[0] / counts[1]


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


@dataclass
class Measured:
    key: str
    name: str
    before: List[float]
    after: List[float]
    flip: noise.SignFlip
    verdict: ComparisonVerdict
    tests: List[str] = field(default_factory=list)

    @property
    def k(self) -> int:
        return len(self.before)

    @property
    def delta(self) -> float:
        return _mean(self.after) - _mean(self.before)

    @property
    def moves(self) -> Dict[str, float]:
        rates = zip(self.tests, self.before, self.after, strict=True)
        return {test: after - before for test, before, after in rates}

    @property
    def on_trials(self) -> bool:
        return noise.uses_trials(list(self.moves.values()))

    @property
    def outcome(self) -> noise.MetricOutcome:
        return noise.MetricOutcome(self.key, self.delta, self.flip.p, self.moves)

    def view(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "tests": self.k,
            "before": round(_mean(self.before), _DECIMALS),
            "after": round(_mean(self.after), _DECIMALS),
            "delta": round(self.delta, _DECIMALS),
            "noise": round(self.flip.noise, _DECIMALS),
            "p": round(self.flip.p, _P_DECIMALS),
            "verdict": self.verdict.value,
        }


def _seed(before: Side, after: Side, key: str) -> str:
    return f"{before.run.id}:{after.run.id}:{key}"


def _measured(
    key: str, name: str, before: Dict[str, List[int]], after: Dict[str, List[int]], seed: str
) -> Measured:
    tests = sorted(set(before) & set(after))
    rates_before = [_rate(before[t]) for t in tests]
    rates_after = [_rate(after[t]) for t in tests]
    diffs = [a - b for a, b in zip(rates_after, rates_before, strict=True)]
    if noise.uses_trials(diffs):
        flip = noise.shuffled_trials([before[t] for t in tests], [after[t] for t in tests])
    else:
        flip = noise.sign_flip(diffs, seed)
    verdict = noise.metric_verdict(len(tests), _mean(diffs), flip.p)
    return Measured(key, name, rates_before, rates_after, flip, verdict, tests)


def measure_metric(key: str, before: Side, after: Side) -> Measured:
    name = after.names.get(key) or before.names.get(key) or key
    rates = before.rates.get(key, {}), after.rates.get(key, {})
    return _measured(key, name, *rates, _seed(before, after, key))


def _held_out(before: Side, after: Side) -> Optional[Dict[str, Any]]:
    """The held-out tests as one verdict, on the share of trials that passed every check both
    runs have."""
    seed = _seed(before, after, "held_out")
    measured = _measured("held_out", "", before.held_out, after.held_out, seed)
    if not measured.k:
        return None
    return {name: value for name, value in measured.view().items() if name != "name"}


def _paired_means(
    before: Dict[str, List[float]], after: Dict[str, List[float]]
) -> Optional[Tuple[List[float], List[float]]]:
    tests = sorted(t for t in set(before) & set(after) if before[t] and after[t])
    means_before = [_mean(before[t]) for t in tests]
    means_after = [_mean(after[t]) for t in tests]
    if not any(means_before) and not any(means_after):
        return None
    return means_before, means_after


def _cost(before: Side, after: Side) -> Optional[Dict[str, Any]]:
    """Agent cost per conversation, where lower is better."""
    paired = _paired_means(before.cost, after.cost)
    if paired is None:
        return None
    means_before, means_after = paired
    lower = [b - a for a, b in zip(means_after, means_before, strict=True)]
    flip = noise.sign_flip(lower, _seed(before, after, "cost"))
    return {
        "before": round(_mean(means_before), 4),
        "after": round(_mean(means_after), 4),
        "verdict": noise.metric_verdict(len(lower), _mean(lower), flip.p).value,
    }


def _seconds(before: Side, after: Side) -> Optional[Dict[str, Any]]:
    """Seconds per conversation, with no verdict: a busy machine slows every test at once,
    which a paired test reads as a real change."""
    paired = _paired_means(before.seconds, after.seconds)
    if paired is None:
        return None
    return {"before": round(_mean(paired[0]), 2), "after": round(_mean(paired[1]), 2)}


def _share(counts: Sequence[int]) -> str:
    return f"{counts[0]}/{counts[1]}"


def _failing(counts: Sequence[int]) -> bool:
    """One failed trial fails the test, as in ``outcomes.outcome_of_trials``."""
    passed, judged = counts
    return passed < judged


def _changed(before: Side, after: Side) -> Tuple[List[str], List[str]]:
    """The tests that now fail, and those that now pass."""
    to_fail, to_pass = [], []
    for test in sorted(set(before.tests) & set(after.tests)):
        failing_before, failing_after = _failing(before.tests[test]), _failing(after.tests[test])
        if failing_after and not failing_before:
            to_fail.append(test)
        elif failing_before and not failing_after:
            to_pass.append(test)
    return to_fail, to_pass


def _flipped(db: Session, before: Side, after: Side) -> Dict[str, Any]:
    to_fail, to_pass = _changed(before, after)
    labels = test_labels(db, to_fail[:MAX_FLIPPED] + to_pass[:MAX_FLIPPED])

    def entry(test: str, sample_side: Side) -> Dict[str, Any]:
        shared = _metrics_of(before, test) & _metrics_of(after, test)
        samples = sample_side.failing_samples.get(test, {})
        trace_id, span_id = next((samples[k] for k in samples if k in shared), (None, None))
        view = {
            "test": clip(labels.get(test), FLIPPED_LABEL_CHARS) or test,
            "before": _share(before.tests[test]),
            "after": _share(after.tests[test]),
            "trace_id": trace_id,
            "span_id": span_id,
        }
        return prune(view)

    flipped: Dict[str, Any] = {"to_fail": [entry(t, after) for t in to_fail[:MAX_FLIPPED]]}
    if len(to_fail) > MAX_FLIPPED:
        flipped["more_to_fail"] = len(to_fail) - MAX_FLIPPED
    flipped["to_pass"] = len(to_pass)
    if 0 < len(to_pass) <= MAX_FLIPPED:
        flipped["to_pass_tests"] = [entry(t, before) for t in to_pass]
    return flipped


def _effects(before: Side, after: Side) -> List[Dict[str, Any]]:
    failing = set(before.effect_failing) | set(after.effect_failing)
    keys = sorted(failing & set(before.names) & set(after.names))
    return [
        {
            "metric": after.names.get(k) or before.names.get(k) or k,
            "failing_before": before.effect_failing.get(k, 0),
            "failing_after": after.effect_failing.get(k, 0),
        }
        for k in keys
    ]


#: A surface's parts, and where its content keeps each.
_SURFACE_PARTS = {"prompt": "prompts", "tools": "tools", "model": "models"}


def _surface(db: Session, before: TestRun, after: TestRun) -> Optional[Dict[str, str]]:
    """What changed in the agent, leaving out a part neither run's traces recorded."""
    old = db.get(AgentSurface, before.surface_id) if before.surface_id else None
    new = db.get(AgentSurface, after.surface_id) if after.surface_id else None
    if old is None or new is None:
        return None
    return {
        part: "same" if getattr(old, f"{part}_hash") == getattr(new, f"{part}_hash") else "changed"
        for part, content in _SURFACE_PARTS.items()
        if old.content.get(content) or new.content.get(content)
    }


def _code(db: Session, run: TestRun) -> Optional[Dict[str, Any]]:
    return code_summary(db.get(CodeVersion, run.code_version_id) if run.code_version_id else None)


def _run_view(
    db: Session, side: Side, kind: Optional[str] = None, branch: Optional[str] = None
) -> Dict[str, Any]:
    view = {
        "id": str(side.run.id),
        "kind": kind,
        "branch": branch,
        "code": _code(db, side.run),
        "trials": side.trials,
    }
    return prune(view)


# --- Close calls -------------------------------------------------------------------------


def _against(
    db: Session, measured: Measured, before: Side, after: Side, indices: Sequence[int]
) -> Dict[str, Any]:
    """The tests that moved against the metric's change, with their pass counts."""
    tests = [measured.tests[i] for i in indices]
    shown = tests[:MAX_FLIPPED]
    labels = test_labels(db, shown)
    entries = [
        {
            "test": clip(labels.get(t), FLIPPED_LABEL_CHARS) or t,
            "before": _share(before.rates[measured.key][t]),
            "after": _share(after.rates[measured.key][t]),
        }
        for t in shown
    ]
    view: Dict[str, Any] = {"metric": measured.name, "against": entries}
    if len(tests) > MAX_FLIPPED:
        view["more_against"] = len(tests) - MAX_FLIPPED
    return view


def _settle(db: Session, measured: Measured, before: Side, after: Side) -> Optional[Dict[str, Any]]:
    if measured.verdict == ComparisonVerdict.TOO_FEW_TESTS:
        return {"metric": measured.name, "tests_now": measured.k, "tests_needed": noise.MIN_TESTS}
    if measured.verdict != ComparisonVerdict.NOT_DISTINGUISHABLE:
        return None
    planned = noise.settle(measured.before, measured.after, measured.delta)
    if planned is None:
        return None
    if planned.against:
        return _against(db, measured, before, after, planned.against)
    return {
        "metric": measured.name,
        "tests_changed": planned.tests_changed,
        "tests_needed": planned.tests_needed,
    }


def _tests(n: int) -> str:
    return f"{n} test" if n == 1 else f"{n} tests"


def _against_text(settle: Dict[str, Any]) -> str:
    entries = settle["against"]
    more = len(entries) - 1 + settle.get("more_against", 0)
    first = entries[0]
    which = f"{first['test']} ({first['before']} to {first['after']})"
    if more:
        which += f" and {_tests(more)} more"
    return (
        f"{which} moved against the rest on {settle['metric']}; check "
        f"{'them' if more else 'it'} first. More trials settle this only if that move is noise."
    )


def _runs_needed(
    verdict: ComparisonVerdict,
    settle: List[Dict[str, Any]],
    measured: Sequence[Measured],
    every_check: Sequence[Measured],
) -> Optional[str]:
    """One line on what would settle the answer, or make a verdict from few tests a broader one."""
    moved = (ComparisonVerdict.BETTER, ComparisonVerdict.WORSE)
    if verdict in moved:
        behind = [*measured, *(m for m in every_check if m.verdict == verdict)]
        most = max(m.k for m in behind)
        if most >= noise.MIN_TESTS:
            return None
        return (
            f"This covers only the {most} tests both runs have. To say how the agent does on "
            f"others, add tests until at least {noise.MIN_TESTS} match."
        )
    alone = next((m for m in [*every_check, *measured] if m.verdict in moved), None)
    if alone:
        return (
            f"{alone.name} is {alone.verdict.value} on its own, but with {len(measured)} metrics "
            "one can move by chance. Add tests to settle it."
        )
    if not settle:
        return "No metric moved by 2 points or more; more runs would not change the answer."
    first = settle[0]
    if "against" in first:
        return _against_text(first)
    if "tests_changed" in first:
        return (
            f"Only {_tests(first['tests_changed'])} moved the same way on {first['metric']}, "
            "so more runs cannot settle it; add tests until at least "
            f"{first['tests_needed']} do."
        )
    return (
        f"{first['metric']} has {_tests(first['tests_now'])} in both runs; add tests until at "
        f"least {first['tests_needed']} match, then run before and after again."
    )


def _method(k: int, before: Side, after: Side, measured: Sequence[Measured], exact: bool) -> str:
    on_trials = [m for m in measured if m.on_trials]
    tests = []
    if not measured or len(on_trials) < len(measured):
        patterns = "all sign patterns" if exact else f"{noise.SAMPLED_PATTERNS:,} sampled patterns"
        tests.append(f"paired sign-flip test on per-test pass rates ({patterns})")
    if on_trials:
        tests.append(f"exact test on trials for a metric with under {noise.MIN_TESTS} tests")
    said = " and ".join(tests)
    together = (
        f", the overall verdict judges the {len(measured)} metrics and the trials that passed "
        "every one of them together"
    )
    return (
        f"{said[0].upper()}{said[1:]}, on {k} matched tests with {before.trials} and "
        f"{after.trials} trials; a metric differs when p <= {noise.ALPHA}"
        f"{together if len(measured) > 1 else ''}."
    )


# --- The tool ----------------------------------------------------------------------------


def _require_finished(run: TestRun) -> None:
    status = run.status.name if run.status else None
    if status != RunStatus.COMPLETED.value:
        raise DevWorkProblem(
            409,
            DevRunError.RUN_NOT_FINISHED,
            f"Run {run.id} is {(status or 'queued').lower()}, not completed.",
            "Wait with get_run_summary until the run is completed, then compare.",
        )


def _measure(before: Side, after: Side) -> List[Measured]:
    keys = sorted(set(before.rates) & set(after.rates))
    measured = [measure_metric(k, before, after) for k in keys]
    # Clear answers first, then by name, so the cap keeps what matters.
    return sorted(measured, key=lambda m: (m.flip.p, m.name))


def _every_check(before: Side, after: Side, metrics: int) -> List[Measured]:
    """With several metrics, the share of trials that passed every one of them."""
    seed = _seed(before, after, "every_check")
    every = _measured("every_check", EVERY_CHECK, before.tests, after.tests, seed)
    return [every] if metrics > 1 and every.k else []


def _overall(
    every_check: Sequence[Measured], measured: Sequence[Measured], seed: str
) -> ComparisonVerdict:
    lines, metrics = [m.outcome for m in every_check], [m.outcome for m in measured]
    if any(m.k >= noise.MIN_TESTS for m in metrics):
        return noise.overall_verdict([*lines, *metrics], seed)
    # On few tests each, one more line to correct for would hide a metric's clear change.
    verdict = noise.overall_verdict(metrics, seed)
    if verdict in (ComparisonVerdict.BETTER, ComparisonVerdict.WORSE):
        return verdict
    return next((m.verdict for m in every_check if m.k >= noise.MIN_TESTS), verdict)


def comparison_result(
    db: Session,
    before: Side,
    after: Side,
    kind: BaselineKind,
) -> Tuple[ComparisonVerdict, Dict[str, Any]]:
    """The verdict and the output, without the stored id and url."""
    measured = _measure(before, after)
    every_check = _every_check(before, after, len(measured))
    listed = [*every_check, *measured]
    verdict = _overall(every_check, measured, _seed(before, after, "joint"))
    exact = noise.counts_every_pattern([m.outcome for m in listed])
    settle = [s for s in (_settle(db, m, before, after) for m in measured) if s]
    matched = set(before.all_tests) & set(after.all_tests)
    result: Dict[str, Any] = {
        "run": _run_view(db, after),
        "baseline": _run_view(db, before, kind.value, baseline_branch(db, after.run, before.run)),
        "verdict": verdict.value,
        "method": _method(len(matched), before, after, measured, exact),
        "runs_needed": _runs_needed(verdict, settle, measured, every_check),
        "held_out": _held_out(before, after),
        "tests_matched": len(matched),
        "tests_only_in_one": len(set(before.all_tests) ^ set(after.all_tests)),
        "metrics": [m.view() for m in listed[:MAX_METRICS]],
        "more_metrics": len(listed) - MAX_METRICS if len(listed) > MAX_METRICS else None,
        "cost_usd_per_conversation": _cost(before, after),
        "seconds_per_conversation": _seconds(before, after),
        "effects": _effects(before, after)[:MAX_EFFECTS],
        "flipped": _flipped(db, before, after),
        "surface": _surface(db, before.run, after.run),
        "settle": settle[:MAX_METRICS],
    }
    return verdict, prune(result, empty=True)


def _read_sides(db: Session, baseline: TestRun, run: TestRun) -> Tuple[Side, Side]:
    """A test held out in one of the runs is held out of the comparison."""
    hidden = held_out_tests(db, [baseline, run])
    before, after = read_side(db, baseline, hidden), read_side(db, run, hidden)
    _keep_shared_metrics(before, after)
    return before, after


@dataclass
class _Explained:
    """What goes together with the tests that now fail, and what it was counted from."""

    view: Dict[str, Any]
    trials: List[explain.Trial]
    counted: List[explain.Difference]
    basis: str


def _explanation(db: Session, before: Side, after: Side) -> Optional[_Explained]:
    """None when too few tests now fail to tell."""
    to_fail, _ = _changed(before, after)
    if len(to_fail) < explain.MIN_TESTS:
        return None
    sides = (before.results, after.results)
    trials = explain.read_trials(db, str(after.run.project_id), to_fail, sides)
    counted = explain.counted_differences(trials)
    pairs, _ = explain_model.pick_pairs(trials)
    if not (counted or pairs):
        return None
    view = {"differences": [d.view() for d in counted]}
    results = [[side.get(test) for side in sides] for test in to_fail]
    basis = hashlib.sha256(json.dumps([results, view], sort_keys=True).encode()).hexdigest()
    return _Explained(view, trials, counted, basis)


def _model_part(db: Session, user: User, explained: _Explained) -> Dict[str, Any]:
    """What the user's evaluation model adds. The comparison stands without it, so whatever goes
    wrong with the model only leaves a note."""
    try:
        model = text_model_for(db, user, resolve_model(db, user, "evaluation"))
        # Gives the connection back: the calls can take a while.
        db.commit()
        return {
            BY_MODEL: explain_model.explain_with_model(model, explained.trials, explained.counted)
        }
    except Exception as error:
        logger.warning("No model explanation for a comparison: %s", type(error).__name__)
        return {"note": NO_MODEL_NOTE}


def _same_as_before(
    db: Session, run: TestRun, baseline: TestRun, explained: _Explained
) -> Optional[Dict[str, Any]]:
    """What a model already wrote for this pair, if it was from the same results."""
    stored = latest_comparison(db, run.id, baseline.id)
    if stored is None or stored.result.get(_BASIS) != explained.basis:
        return None
    earlier = stored.result.get(EXPLANATION) or {}
    return earlier if BY_MODEL in earlier else None


def compare(
    db: Session,
    run: TestRun,
    user: User,
    baseline_choice: str,
    default_branch: Optional[str] = None,
) -> Dict[str, Any]:
    _require_finished(run)
    baseline, kind = choose_baseline(db, run, baseline_choice, default_branch)
    _require_finished(baseline)
    before, after = _read_sides(db, baseline, run)
    verdict, result = comparison_result(db, before, after, kind)
    explained = _explanation(db, before, after)
    if explained is not None:
        result[EXPLANATION] = _same_as_before(db, run, baseline, explained) or {
            **explained.view,
            **_model_part(db, user, explained),
        }
        result[_BASIS] = explained.basis
    return _shown(_store(db, run, baseline, kind.value, verdict, result))


def _shown(result: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in result.items() if key != _BASIS}


def _read_stored(db: Session, run: TestRun, stored: RunComparison) -> Dict[str, Any]:
    """A stored comparison. One from before explanations gets what was counted."""
    result = _shown(stored.result)
    to_fail = (result.get("flipped") or {}).get("to_fail") or []
    if EXPLANATION in result or len(to_fail) < explain.MIN_TESTS:
        return result
    baseline = db.get(TestRun, stored.baseline_run_id)
    if baseline is None or baseline.deleted_at is not None:
        return result
    explained = _explanation(db, *_read_sides(db, baseline, run))
    return {**result, EXPLANATION: explained.view} if explained else result


def read_comparison(db: Session, run: TestRun, baseline_id: str) -> Dict[str, Any]:
    """For the comparison page: the stored verdict for this pair, else one computed and not
    stored, so viewing a page writes nothing."""
    stored = latest_comparison(db, run.id, baseline_id)
    if stored is not None:
        return _read_stored(db, run, stored)
    _require_finished(run)
    baseline, kind = choose_baseline(db, run, baseline_id)
    _require_finished(baseline)
    before, after = _read_sides(db, baseline, run)
    _, result = comparison_result(db, before, after, kind)
    explained = _explanation(db, before, after)
    return {**result, EXPLANATION: explained.view} if explained else result


def _store(
    db: Session,
    run: TestRun,
    baseline: TestRun,
    kind: str,
    verdict: ComparisonVerdict,
    result: Dict[str, Any],
) -> Dict[str, Any]:
    comparison = add_comparison(
        db,
        run,
        baseline,
        kind,
        verdict.value,
        ComparisonMethod.JOINT_SIGN_FLIP_V2.value,
        result,
        dev_work_id=run.dev_work_id,
    )
    url = f"{run_url(run)}/compare?baseline={baseline.id}"
    output = {"comparison_id": str(comparison.id), **result, "url": url}
    comparison.result = output
    db.commit()
    return output
