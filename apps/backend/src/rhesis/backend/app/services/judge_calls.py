"""How many judge calls a run of a test set makes, counted before it starts.

Each metric that applies to a test costs its class's ``MODEL_CALLS_PER_UNIT`` per unit it
judges: one per sent turn for a metric whose target, its own or its default, is a turn,
else one. A simulated conversation's length isn't known before it runs, so it counts its
sent written turns plus its turn limit. Penelope also judges the goal on each simulated
turn to decide when to stop.
"""

import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.test_run import get_ordered_tests_for_test_set
from rhesis.backend.app.services.metric_scope import MetricScope, MetricScopes, scope_kept
from rhesis.backend.metrics.applicability import metric_class, metric_target, needs_model
from rhesis.sdk.metrics.targets import TargetKind


@dataclass(frozen=True)
class JudgeCallEstimate:
    """About how many judge calls a run makes."""

    by_scope: Dict[str, int] = field(default_factory=dict)
    """Calls of the run's metrics, by the scope each comes from."""
    goal_stops: int = 0
    """Penelope's own goal judge, on each turn of a simulated test."""

    @property
    def calls(self) -> int:
        return sum(self.by_scope.values()) + self.goal_stops


def _sent(test: Any) -> int:
    return sum(1 for turn in test.turns or [] if turn.get("reply") is None)


def _simulated(test: Any) -> int:
    """Penelope's turn limit, which counts only the turns it plays after the history."""
    if not test.simulate:
        return 0
    from rhesis.penelope.config import PenelopeConfig

    return test.max_turns or PenelopeConfig.get_default_max_turns()


def _turns(test: Any) -> int:
    if not test.simulate:
        return max(_sent(test), 1)
    return _sent(test) + _simulated(test)


def _calls(metric: Any, test: Any) -> int:
    if not needs_model(metric):
        return 0
    per_unit = getattr(metric_class(metric), "MODEL_CALLS_PER_UNIT", None) or 1
    units = _turns(test) if metric_target(metric) == TargetKind.TURN else 1
    return per_unit * units


def estimate_judge_calls(
    db: Session,
    organization_id: str,
    test_set: Any,
    picked: Optional[List[models.Metric]] = None,
    replay: bool = False,
) -> JudgeCallEstimate:
    """The judge calls a run of ``test_set`` makes, with ``picked`` standing in for the
    run's picks. A ``replay`` re-scores stored conversations, so Penelope doesn't run."""
    ordered = get_ordered_tests_for_test_set(db, test_set.id, organization_id)
    tests = {
        str(test.id): test
        for test in db.query(models.Test).filter(
            models.Test.id.in_([uuid.UUID(test_id) for test_id, _ in ordered])
        )
    }
    scopes = MetricScopes(db, organization_id, test_set=test_set, picked=picked)
    by_scope: Counter = Counter()
    goal_stops = 0
    with scope_kept(db):
        for test_id, _ in ordered:
            test = tests.get(test_id)
            if test is None:
                continue
            for s in scopes.applying(test):
                by_scope[s.scope.value] += _calls(s.subject, test)
            if test.simulate and not replay:
                goal_stops += _simulated(test)
    return JudgeCallEstimate(
        by_scope={s.value: by_scope[s.value] for s in MetricScope if by_scope[s.value]},
        goal_stops=goal_stops,
    )
