"""What goes together with the tests that now fail, counted from the recorded traces.

Each trial of a test that now fails gets its facts, and a fact is shown when failing trials have
it clearly more often than passing trials of the same tests. Other tests say nothing: one that
never needed a tool would count as "not called". ``explain_model`` adds what a model notices,
counted the same way.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import chain
from typing import Any, Dict, FrozenSet, Hashable, List, Mapping, Optional, Sequence, Set, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.services.dev_run import noise
from rhesis.backend.app.services.dev_run.failures import clip
from rhesis.backend.app.services.telemetry.evaluation_trace import stored_trace
from rhesis.sdk.entities.trace import Trace
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.schemas import StatusCode

#: One test can differ in many ways by chance.
MIN_TESTS = 2
#: Most tests, and trials of each on one side, to read.
MAX_TESTS = 10
MAX_TRIALS = 5
MAX_DIFFERENCES = 3
#: How much more often failing trials must have a fact.
MIN_GAP = 0.5
PATTERNS = 4_000
TOOL_CHARS = 60
_EMPTY_OUTPUTS = ("", "[]", "{}", "null", "None")


@dataclass
class Trial:
    """One trial of a test that now fails."""

    test: str
    passed: bool
    traces: List[Trace] = field(default_factory=list)
    #: The test result it is, when it comes from the run being compared.
    result_id: Optional[str] = None


@dataclass(frozen=True)
class Difference:
    what: str
    failing: int
    of_failing: int
    passing: int
    of_passing: int
    #: A failing test result of the run being compared that shows it.
    example: Optional[str] = None

    def view(self) -> Dict[str, Any]:
        return {
            "what": self.what,
            "failing": f"{self.failing} of {self.of_failing}",
            "passing": f"{self.passing} of {self.of_passing}",
            **({"example": self.example} if self.example else {}),
        }


# --- Counting ----------------------------------------------------------------------------


@dataclass
class _Group:
    """A test's trials, the failing ones first."""

    trials: List[int]
    failing: int

    @property
    def weight(self) -> float:
        """What one more failing trial with a fact adds to the fact's gap."""
        return len(self.trials) / (len(self.trials) - self.failing)


@dataclass
class _Spread:
    """Where a fact holds, as bits, to score many deals quickly. Its gap is the failing trials
    with the fact, beyond what each test's passing trials predict."""

    base: float
    #: The group, the trials in it with the fact, and the group's weight.
    parts: List[Tuple[int, int, float]]
    largest: float

    @classmethod
    def of(cls, having: FrozenSet[int], groups: Sequence[_Group]) -> "_Spread":
        base, largest, parts = 0.0, 0.0, []
        for n, group in enumerate(groups):
            have = [i for i in group.trials if i in having]
            if len(have) in (0, len(group.trials)):
                continue
            lost = group.failing * len(have) / (len(group.trials) - group.failing)
            base -= lost
            largest += group.weight * min(len(have), group.failing) - lost
            parts.append((n, sum(1 << i for i in have), group.weight))
        return cls(base, parts, largest)

    def gap(self, failing: Sequence[int]) -> float:
        hits = (weight * (have & failing[n]).bit_count() for n, have, weight in self.parts)
        return self.base + sum(hits)

    def tests_moved(self, failing: Sequence[int], groups: Sequence[_Group]) -> int:
        """The tests whose failing trials have the fact more often than their passing ones."""
        return sum(
            (have & failing[n]).bit_count() * len(groups[n].trials)
            > have.bit_count() * groups[n].failing
            for n, have, _ in self.parts
        )


def _groups(trials: Sequence[Trial], only: Optional[Set[int]] = None) -> List[_Group]:
    by_test: Dict[str, Tuple[List[int], List[int]]] = defaultdict(lambda: ([], []))
    for i, one in enumerate(trials):
        if only is None or i in only:
            by_test[one.test][one.passed].append(i)
    return [_Group(failed + ok, len(failed)) for failed, ok in by_test.values() if failed and ok]


def can_confirm(trials: Sequence[Trial], only: Optional[Set[int]] = None) -> bool:
    """Whether a fact that splits these trials perfectly could pass as more than chance."""
    groups = _groups(trials, only)
    deals = math.prod(math.comb(len(g.trials), g.failing) for g in groups)
    return len(groups) >= MIN_TESTS and 1 / deals <= noise.ALPHA


def _confirmed(
    groups: Sequence[_Group], having: Mapping[Hashable, Set[int]]
) -> Dict[Hashable, float]:
    """The facts whose gap is clear, with that gap. Passing and failing are dealt anew within
    each test, and the largest gap of any fact must rarely reach it that way."""
    failing_total = sum(g.failing for g in groups)
    real = [sum(1 << i for i in g.trials[: g.failing]) for g in groups]
    # Facts that hold for the same trials are one fact to the count.
    spreads = {have: _Spread.of(have, groups) for have in map(frozenset, having.values())}
    clear = {}
    for key, have in having.items():
        spread = spreads[frozenset(have)]
        gap = spread.gap(real)
        if gap < MIN_GAP * failing_total or not failing_total:
            continue
        if spread.tests_moved(real, groups) >= MIN_TESTS:
            clear[key] = gap
    if not clear:
        return {}
    smallest = min(clear.values()) - 1e-9
    rivals = [spread for spread in spreads.values() if spread.largest >= smallest]
    bits = [[1 << i for i in g.trials] for g in groups]
    rng, reached = random.Random(0), dict.fromkeys(clear, 0)
    for _ in range(PATTERNS):
        dealt = [sum(rng.sample(each, g.failing)) for each, g in zip(bits, groups, strict=True)]
        largest = max(spread.gap(dealt) for spread in rivals) + 1e-9
        for key, gap in clear.items():
            reached[key] += largest >= gap
    return {
        key: gap for key, gap in clear.items() if (reached[key] + 1) / (PATTERNS + 1) <= noise.ALPHA
    }


def differences(
    trials: Sequence[Trial],
    having: Mapping[Hashable, Set[int]],
    texts: Mapping[Hashable, str],
    unseen: Optional[Set[int]] = None,
) -> List[Difference]:
    """The facts that go together with failing, clearest first. ``having`` names the trials with
    each fact. A fact someone read off some trials has to hold on the ``unseen`` ones."""
    gaps = _confirmed(_groups(trials, unseen), having)
    groups = _groups(trials)
    failed = {i for g in groups for i in g.trials[: g.failing]}
    passed = {i for g in groups for i in g.trials[g.failing :]}
    return [
        Difference(
            texts[k],
            len(having[k] & failed),
            len(failed),
            len(having[k] & passed),
            len(passed),
            next((r for i in sorted(having[k] & failed) if (r := trials[i].result_id)), None),
        )
        for k in sorted(gaps, key=lambda k: (-gaps[k], texts[k]))
    ]


# --- Facts from the traces ---------------------------------------------------------------


def _tool_facts(one: Trial) -> Tuple[Set[str], Set[str]]:
    """The tools this trial called, and what happened with them."""
    called, facts = set(), set()
    for span in chain.from_iterable(trace.spans() for trace in one.traces):
        if span.kind != AIAttributes.OPERATION_TOOL_INVOKE:
            continue
        name = clip(span.tool_name or span.span_name, TOOL_CHARS)
        called.add(name)
        if span.status_code == StatusCode.ERROR.value:
            facts.add(f"`{name}` ended with an error")
        elif span.output is not None and str(span.output).strip() in _EMPTY_OUTPUTS:
            facts.add(f"`{name}` returned nothing")
    return called, facts


def counted_differences(trials: Sequence[Trial]) -> List[Difference]:
    # Without a trace nothing is known about a trial, which is not the same as "didn't happen".
    trials = [one for one in trials if one.traces]
    found = [_tool_facts(one) for one in trials]
    every_tool = set().union(*(called for called, _ in found))
    having: Dict[str, Set[int]] = defaultdict(set)
    for i, (called, facts) in enumerate(found):
        facts = facts | {f"`{name}` was called" for name in called}
        facts |= {f"`{name}` was not called" for name in every_tool - called}
        for fact in facts:
            having[fact].add(i)
    return differences(trials, having, {fact: fact for fact in having})[:MAX_DIFFERENCES]


# --- Reading the trials -------------------------------------------------------------------


def _traces(db: Session, project_id: str, result_ids: Sequence[str]) -> Dict[str, List[Trace]]:
    span = models.Trace
    rows = db.scalars(
        select(span)
        .where(span.test_result_id.in_(result_ids), span.project_id == project_id)
        .order_by(span.start_time)
    ).all()
    by_trace: Dict[Tuple[str, str], List[Any]] = defaultdict(list)
    for row in rows:
        by_trace[(str(row.test_result_id), row.trace_id)].append(row)
    found: Dict[str, List[Trace]] = defaultdict(list)
    for (result_id, trace_id), spans in by_trace.items():
        trace: Optional[Trace] = stored_trace(trace_id, project_id, spans)
        if trace is not None:
            found[result_id].append(trace)
    return found


def read_trials(
    db: Session, project_id: str, tests: Sequence[str], sides: Sequence[Mapping[str, Any]]
) -> List[Trial]:
    """The trials of ``tests`` on both sides that have a trace. Each side maps a test to its
    results: {result id: passed}. The run being compared comes last."""
    chosen = {
        result_id: Trial(test, passed, result_id=result_id if side is sides[-1] else None)
        for test in tests[:MAX_TESTS]
        for side in sides
        for result_id, passed in sorted(side.get(test, {}).items())[:MAX_TRIALS]
    }
    for result_id, traces in _traces(db, project_id, list(chosen)).items():
        chosen[result_id].traces = traces
    return [one for one in chosen.values() if one.traces]
