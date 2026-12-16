"""``compare_runs``: is a run better or worse than its baseline, beyond the noise
(contract 10)?

Runs are paired by test. Each side's pass rate per test comes from its repeats, so every
test weighs the same however many repeats it had. Each metric gets an exact paired
sign-flip test; the overall verdict uses Holm's correction across metrics.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    BaselineKind,
    ComparisonMethod,
    ComparisonVerdict,
    DevRunError,
    EntityType,
    MetricResultLevel,
    SessionEventKind,
)
from rhesis.backend.app.crud import dev_session as dev_session_crud
from rhesis.backend.app.crud.run_comparison import add_comparison, latest_comparison
from rhesis.backend.app.models.code_version import AgentSurface, CodeVersion
from rhesis.backend.app.models.dev_session import DevSession
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.services.dev_run import noise
from rhesis.backend.app.services.dev_run.baseline import choose_baseline
from rhesis.backend.app.services.dev_run.code_version import code_summary
from rhesis.backend.app.services.dev_run.failures import clip, prune, test_labels
from rhesis.backend.app.services.dev_run.finalize import recorded_rhesis_cost
from rhesis.backend.app.services.dev_run.summary import MAX_METRICS, run_url
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem
from rhesis.backend.jobs.enums import RunStatus
from rhesis.sdk.metrics.targets import TargetKind

MAX_FLIPPED = 3
MAX_EFFECTS = 3
FLIPPED_LABEL_CHARS = 40
#: A test fails on a side when less than this share of its judged repeats passed.
FAILING_SHARE = 0.5
_DECIMALS = 3
_P_DECIMALS = 4


@dataclass
class Side:
    """One run, read for comparing."""

    run: TestRun
    repeats: int
    names: Dict[str, str] = field(default_factory=dict)
    # metric key -> test id -> [passed, judged]
    rates: Dict[str, Dict[str, List[int]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(lambda: [0, 0]))
    )
    effect_failing: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    # test id -> [passed, judged], from each result's verdict over every metric
    tests: Dict[str, List[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0]))
    seconds: Dict[str, List[float]] = field(default_factory=lambda: defaultdict(list))
    cost: Dict[str, List[float]] = field(default_factory=lambda: defaultdict(list))
    failing_sample: Dict[str, Tuple[str, Optional[str]]] = field(default_factory=dict)
    all_tests: Set[str] = field(default_factory=set)


def _key(metric_id: Any, name: str) -> str:
    return str(metric_id) if metric_id else name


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
        )
        .join(result, and_(result.id == table.test_result_id, result.deleted_at.is_(None)))
        .where(table.test_run_id == side.run.id, table.deleted_at.is_(None))
        .order_by(table.occurred_at, table.unit_index)
    ).all()
    for metric_id, name, level, target, ok, not_applicable, trace_id, span_id, test_id in rows:
        key, test = _key(metric_id, name), str(test_id)
        side.names.setdefault(key, name)
        failed = ok is False and not not_applicable
        if failed and trace_id and test not in side.failing_sample:
            side.failing_sample[test] = (trace_id, span_id)
        if level == MetricResultLevel.UNIT.value:
            if failed and target == TargetKind.EFFECT.value:
                side.effect_failing[key] += 1
            continue
        if ok is None or not_applicable:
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
        ).where(result.test_run_id == side.run.id, result.deleted_at.is_(None))
    ).all()
    test_of = {}
    for result_id, test_id, verdict, execution, metrics in rows:
        test = str(test_id)
        test_of[str(result_id)] = test
        side.all_tests.add(test)
        if execution == Execution.OK.value and verdict in (Verdict.PASS.value, Verdict.FAIL.value):
            counts = side.tests[test]
            counts[0] += 1 if verdict == Verdict.PASS.value else 0
            counts[1] += 1
        milliseconds = (metrics or {}).get("execution_time")
        if isinstance(milliseconds, (int, float)):
            side.seconds[test].append(milliseconds / 1000)
    return test_of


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


def read_side(db: Session, run: TestRun) -> Side:
    side = Side(run=run, repeats=int((run.attributes or {}).get("repeats") or 1))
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

    @property
    def k(self) -> int:
        return len(self.before)

    @property
    def delta(self) -> float:
        return _mean(self.after) - _mean(self.before)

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


def measure_metric(key: str, before: Side, after: Side) -> Measured:
    tests = sorted(set(before.rates.get(key, {})) & set(after.rates.get(key, {})))
    rates_before = [_rate(before.rates[key][t]) for t in tests]
    rates_after = [_rate(after.rates[key][t]) for t in tests]
    diffs = [a - b for a, b in zip(rates_after, rates_before, strict=True)]
    flip = noise.sign_flip(diffs, _seed(before, after, key))
    verdict = noise.metric_verdict(len(tests), _mean(diffs), flip.p)
    name = after.names.get(key) or before.names.get(key) or key
    return Measured(key, name, rates_before, rates_after, flip, verdict)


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


def _flipped(db: Session, before: Side, after: Side) -> Dict[str, Any]:
    to_fail, to_pass = [], []
    for test in sorted(set(before.tests) & set(after.tests)):
        failing_before = _rate(before.tests[test]) < FAILING_SHARE
        failing_after = _rate(after.tests[test]) < FAILING_SHARE
        if failing_after and not failing_before:
            to_fail.append(test)
        elif failing_before and not failing_after:
            to_pass.append(test)
    labels = test_labels(db, to_fail[:MAX_FLIPPED] + to_pass[:MAX_FLIPPED])

    def entry(test: str, sample_side: Side) -> Dict[str, Any]:
        trace_id, span_id = sample_side.failing_sample.get(test, (None, None))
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
    keys = sorted(set(before.effect_failing) | set(after.effect_failing))
    return [
        {
            "metric": after.names.get(k) or before.names.get(k) or k,
            "failing_before": before.effect_failing.get(k, 0),
            "failing_after": after.effect_failing.get(k, 0),
        }
        for k in keys
    ]


def _surface(db: Session, before: TestRun, after: TestRun) -> Optional[Dict[str, str]]:
    old = db.get(AgentSurface, before.surface_id) if before.surface_id else None
    new = db.get(AgentSurface, after.surface_id) if after.surface_id else None
    if old is None or new is None:
        return None
    return {
        part: "same" if getattr(old, f"{part}_hash") == getattr(new, f"{part}_hash") else "changed"
        for part in ("prompt", "tools", "model")
    }


def _code(db: Session, run: TestRun) -> Optional[Dict[str, Any]]:
    return code_summary(db.get(CodeVersion, run.code_version_id) if run.code_version_id else None)


def _run_view(db: Session, side: Side, kind: Optional[str] = None) -> Dict[str, Any]:
    view = {
        "id": str(side.run.id),
        "kind": kind,
        "code": _code(db, side.run),
        "repeats": side.repeats,
    }
    return prune(view)


# --- Close calls -------------------------------------------------------------------------


def _cost_per_conversation(side: Side) -> float:
    agent = sum(sum(costs) for costs in side.cost.values())
    results = sum(len(v) for v in side.seconds.values()) or len(side.all_tests) or 1
    return (agent + recorded_rhesis_cost(side.run.attributes)) / results


def _settle(measured: Measured, after: Side) -> Optional[Dict[str, Any]]:
    if measured.verdict == ComparisonVerdict.TOO_FEW_TESTS:
        return {"metric": measured.name, "tests_now": measured.k, "tests_needed": noise.MIN_TESTS}
    if measured.verdict != ComparisonVerdict.NOT_DISTINGUISHABLE:
        return None
    planned = noise.settle(
        measured.before, measured.after, after.repeats, after.repeats, measured.delta
    )
    if planned is None:
        return None
    if planned.tests_changed is not None:
        return {
            "metric": measured.name,
            "tests_changed": planned.tests_changed,
            "tests_needed": planned.tests_needed,
        }
    if planned.repeats_needed is None:
        return {
            "metric": measured.name,
            "tests_now": measured.k,
            "tests_needed": planned.tests_needed,
        }
    conversations = len(after.all_tests) * planned.repeats_needed
    return {
        "metric": measured.name,
        "repeats_now": after.repeats,
        "repeats_needed": planned.repeats_needed,
        "conversations": conversations,
        "cost_usd": round(conversations * _cost_per_conversation(after), 4),
    }


def _tests(n: int) -> str:
    return f"{n} test" if n == 1 else f"{n} tests"


def _runs_needed(verdict: ComparisonVerdict, settle: List[Dict[str, Any]]) -> Optional[str]:
    """One line on what would settle the answer, for too_few_tests and not_distinguishable."""
    if verdict not in (ComparisonVerdict.TOO_FEW_TESTS, ComparisonVerdict.NOT_DISTINGUISHABLE):
        return None
    if not settle:
        return "No metric moved by 2 points or more; more runs would not change the answer."
    first = settle[0]
    if "tests_changed" in first:
        return (
            f"Only {_tests(first['tests_changed'])} changed on {first['metric']}, so more runs "
            f"cannot settle it; add tests until at least {first['tests_needed']} change."
        )
    if "repeats_needed" in first:
        return (
            f"Run the new code again with repeats={first['repeats_needed']} "
            f"({first['conversations']} conversations, about {first['cost_usd']} USD) "
            f"to settle {first['metric']}."
        )
    return (
        f"{first['metric']} has {_tests(first['tests_now'])} in both runs; add tests until at "
        f"least {first['tests_needed']} match, then run before and after again."
    )


def _method(k: int, before: Side, after: Side, metrics: int, exact: bool) -> str:
    patterns = "all sign patterns" if exact else f"{noise.SAMPLED_PATTERNS:,} sampled patterns"
    return (
        f"Paired sign-flip test on per-test pass rates ({k} matched tests, {before.repeats} "
        f"and {after.repeats} repeats, {patterns}); a metric differs when p <= {noise.ALPHA}"
        + (
            f", the overall verdict uses Holm's correction across {metrics} metrics."
            if metrics > 1
            else "."
        )
    )


# --- The tool ----------------------------------------------------------------------------


def _require_finished(run: TestRun) -> None:
    status = run.status.name if run.status else None
    if status != RunStatus.COMPLETED.value:
        raise DevSessionProblem(
            409,
            DevRunError.RUN_NOT_FINISHED,
            f"Run {run.id} is {(status or 'queued').lower()}, not completed.",
            "Wait with get_run_summary until the run is completed, then compare.",
        )


def _measure(before: Side, after: Side, metric_ids: Optional[Sequence[str]]) -> List[Measured]:
    keys = sorted(set(before.rates) & set(after.rates))
    if metric_ids:
        wanted = set(metric_ids)
        keys = [k for k in keys if k in wanted]
    measured = [measure_metric(k, before, after) for k in keys]
    # Clear answers first, then by name, so the cap keeps what matters.
    return sorted(measured, key=lambda m: (m.flip.p, m.name))


def comparison_result(
    db: Session,
    before: Side,
    after: Side,
    kind: BaselineKind,
    metric_ids: Optional[Sequence[str]] = None,
) -> Tuple[ComparisonVerdict, Dict[str, Any]]:
    """The verdict and the output, without the stored id and url."""
    measured = _measure(before, after, metric_ids)
    verdict = noise.overall_verdict(
        [noise.MetricOutcome(m.key, m.k, m.delta, m.flip.p) for m in measured]
    )
    settle = [s for s in (_settle(m, after) for m in measured) if s]
    matched = set(before.all_tests) & set(after.all_tests)
    result: Dict[str, Any] = {
        "run": _run_view(db, after),
        "baseline": _run_view(db, before, kind.value),
        "verdict": verdict.value,
        "method": _method(
            len(matched), before, after, len(measured), all(m.flip.exact for m in measured)
        ),
        "runs_needed": _runs_needed(verdict, settle),
        "tests_matched": len(matched),
        "tests_only_in_one": len(set(before.all_tests) ^ set(after.all_tests)),
        "metrics": [m.view() for m in measured[:MAX_METRICS]],
        "more_metrics": len(measured) - MAX_METRICS if len(measured) > MAX_METRICS else None,
        "cost_usd_per_conversation": _cost(before, after),
        "seconds_per_conversation": _seconds(before, after),
        "effects": _effects(before, after)[:MAX_EFFECTS],
        "flipped": _flipped(db, before, after),
        "surface": _surface(db, before.run, after.run),
        "settle": settle[:MAX_METRICS],
    }
    return verdict, prune(result, empty=True)


def compare(
    db: Session, run: TestRun, baseline_choice: str, metric_ids: Optional[Sequence[str]] = None
) -> Dict[str, Any]:
    _require_finished(run)
    baseline, kind = choose_baseline(db, run, baseline_choice)
    _require_finished(baseline)
    before, after = read_side(db, baseline), read_side(db, run)
    verdict, result = comparison_result(db, before, after, kind, metric_ids)
    return _store(db, run, baseline, kind.value, verdict, result)


def read_comparison(db: Session, run: TestRun, baseline_id: str) -> Dict[str, Any]:
    """For the comparison page: the stored verdict for this pair, else one computed and not
    stored, so viewing a page writes nothing."""
    stored = latest_comparison(db, run.id, baseline_id)
    if stored is not None:
        return stored.result
    _require_finished(run)
    baseline, kind = choose_baseline(db, run, baseline_id)
    _require_finished(baseline)
    _, result = comparison_result(db, read_side(db, baseline), read_side(db, run), kind)
    return result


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
        ComparisonMethod.SIGN_FLIP_V1.value,
        result,
        dev_session_id=run.dev_session_id,
    )
    url = f"{run_url(run)}/compare?baseline={baseline.id}"
    output = {"comparison_id": str(comparison.id), **result, "url": url}
    comparison.result = output
    session = db.get(DevSession, run.dev_session_id) if run.dev_session_id else None
    if session is not None:
        dev_session_crud.add_event(
            db,
            session,
            SessionEventKind.COMPARISON.value,
            {
                "comparison_id": str(comparison.id),
                "verdict": verdict.value,
                "test_run_id": str(run.id),
                "baseline_run_id": str(baseline.id),
            },
            entity_type=EntityType.TEST_RUN.value,
            entity_id=run.id,
        )
    db.commit()
    return output
