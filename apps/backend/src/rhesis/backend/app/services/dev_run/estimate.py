"""What a run will cost and how long it will take, before anything is spent (contract 7.5).

Agent cost and time come from the endpoint's last completed run. Rhesis cost is Penelope's
turns plus one judge call per metric per conversation, at typical prompt sizes, priced
with the models this user's runs use. Low and high bracket the point estimate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import RunOrigin
from rhesis.backend.app.crud.test_run import get_usage_statistics_for_runs
from rhesis.backend.app.models.dev_session import DevSession
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.status import Status
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota.hosted_pricing import cost_usd, priced_as
from rhesis.backend.app.schemas.dev_run import BudgetFit, CostRange, Range, RunEstimate
from rhesis.backend.app.services.dev_run import noise
from rhesis.backend.app.services.dev_run.finalize import RHESIS_USAGE_KEY
from rhesis.backend.app.services.dev_run.origin import ESTIMATE_KEY
from rhesis.backend.app.utils.user_model_utils import model_name_for
from rhesis.backend.jobs.enums import RunStatus

LOW, HIGH = 0.8, 1.5
SECONDS_PER_TURN = 20
DEFAULT_MAX_TURNS = 10
# Typical prompt sizes for one Penelope turn and one judge call.
PENELOPE_TOKENS = (2500, 300)
JUDGE_TOKENS = (3000, 400)
_FINISHED = (
    RunStatus.COMPLETED.value,
    RunStatus.PARTIAL.value,
    RunStatus.FAILED.value,
    RunStatus.CANCELLED.value,
)


@dataclass(frozen=True)
class RunShape:
    tests: List[Test]
    repeats: int
    metrics: int
    concurrency: int

    @property
    def conversations(self) -> int:
        return len(self.tests) * self.repeats

    def turns(self) -> tuple[float, float]:
        """Mean turns per conversation, low and high (Penelope may stop early)."""
        low = high = 0.0
        for test in self.tests:
            config = test.test_configuration or {}
            if not config.get("goal"):
                low, high = low + 1, high + 1
                continue
            most = config.get("max_turns") or DEFAULT_MAX_TURNS
            low += config.get("min_turns") or max(1, most // 2)
            high += most
        count = max(len(self.tests), 1)
        return low / count, high / count

    def multi_turn_share(self) -> float:
        multi = sum(1 for test in self.tests if (test.test_configuration or {}).get("goal"))
        return multi / max(len(self.tests), 1)


@dataclass(frozen=True)
class History:
    cost_per_conversation: Optional[float]
    seconds_per_conversation: float
    basis: str


def run_seconds(attributes: Dict[str, Any]) -> Optional[float]:
    try:
        started = datetime.fromisoformat(attributes["started_at"])
        ended = datetime.fromisoformat(attributes["completed_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return max((ended - started).total_seconds(), 0.0)


def last_run_history(
    db: Session, endpoint: Endpoint, shape: RunShape, organization_id: str
) -> History:
    """Per-conversation cost and wall time of the endpoint's last completed run."""
    run = (
        db.query(TestRun)
        .join(TestConfiguration, TestRun.test_configuration_id == TestConfiguration.id)
        .join(Status, TestRun.status_id == Status.id)
        .filter(
            TestConfiguration.endpoint_id == endpoint.id,
            Status.name == RunStatus.COMPLETED.value,
            TestRun.deleted_at.is_(None),
        )
        .order_by(TestRun.created_at.desc())
        .first()
    )
    results = (run.attributes or {}).get("total_tests") if run else None
    seconds = run_seconds(run.attributes or {}) if run else None
    if not run or not results or seconds is None:
        low, high = shape.turns()
        per = SECONDS_PER_TURN * (low + high) / 2
        waves = math.ceil(len(shape.tests) / max(shape.concurrency, 1)) / max(len(shape.tests), 1)
        return History(None, per * waves, "no earlier run")
    usage = get_usage_statistics_for_runs(db, [run.id], organization_id).get(str(run.id), {})
    cost = usage.get("total_cost_usd") or 0.0
    per_cost = cost / results if usage.get("models") else None
    per_seconds = seconds / results
    cost_text = f"{per_cost:.3f} USD and " if per_cost is not None else ""
    return History(
        per_cost,
        per_seconds,
        f"last run of {endpoint.name}: {cost_text}{per_seconds:.0f} s per conversation",
    )


def rhesis_cost(db: Session, user: User, shape: RunShape) -> Range:
    """Penelope's turns plus the judges, priced on this user's models."""
    low_turns, high_turns = shape.turns()
    penelope = cost_usd(priced_as(model_name_for(db, user, "execution")), *PENELOPE_TOKENS)
    judge = cost_usd(priced_as(model_name_for(db, user, "evaluation")), *JUDGE_TOKENS)
    share = shape.multi_turn_share()
    per_low = share * low_turns * penelope + shape.metrics * judge
    per_high = share * high_turns * penelope + shape.metrics * judge
    return Range(
        low=round(per_low * shape.conversations * LOW, 4),
        high=round(per_high * shape.conversations * HIGH, 4),
    )


def _run_cost(run: TestRun, usage: Dict[str, Any]) -> float:
    attributes = run.attributes or {}
    if (attributes.get("status") or "") not in _FINISHED:
        return float(attributes.get(ESTIMATE_KEY) or 0.0)
    rhesis = (attributes.get(RHESIS_USAGE_KEY) or {}).get("cost_usd") or 0.0
    return float(usage.get("total_cost_usd") or 0.0) + float(rhesis)


def session_spent(db: Session, session: DevSession) -> float:
    """What the session's runs cost; a run still going counts its estimate's high end."""
    runs = (
        db.query(TestRun)
        .filter(
            TestRun.dev_session_id == session.id,
            TestRun.origin == RunOrigin.LOCAL.value,
            TestRun.deleted_at.is_(None),
        )
        .all()
    )
    if not runs:
        return 0.0
    usage = get_usage_statistics_for_runs(
        db, [run.id for run in runs], str(session.organization_id)
    )
    return round(sum(_run_cost(run, usage.get(str(run.id), {})) for run in runs), 4)


def budget_fit(db: Session, session: DevSession, high: float) -> BudgetFit:
    spent = session_spent(db, session)
    if session.budget_usd is None:
        return BudgetFit(limit_usd=None, spent_usd=spent, left_usd=None, fits=False)
    limit = float(session.budget_usd)
    left = round(limit - spent, 4)
    return BudgetFit(limit_usd=limit, spent_usd=spent, left_usd=left, fits=high <= left)


def estimate_run(
    db: Session,
    user: User,
    session: DevSession,
    endpoint: Endpoint,
    shape: RunShape,
    execution: str,
    dry_run: bool,
) -> RunEstimate:
    history = last_run_history(db, endpoint, shape, str(session.organization_id))
    conversations = shape.conversations
    rhesis = rhesis_cost(db, user, shape)
    agent = None
    if history.cost_per_conversation is not None:
        point = history.cost_per_conversation * conversations
        agent = Range(low=round(point * LOW, 4), high=round(point * HIGH, 4))
    low = rhesis.low + (agent.low if agent else 0.0)
    high = rhesis.high + (agent.high if agent else 0.0)
    minutes = history.seconds_per_conversation * conversations / 60
    return RunEstimate(
        dry_run=dry_run,
        conversations=conversations,
        tests=len(shape.tests),
        repeats=shape.repeats,
        cost_usd=CostRange(low=round(low, 4), high=round(high, 4), agent=agent, rhesis=rhesis),
        minutes=Range(
            low=round(max(minutes * LOW, 0.1), 1), high=round(max(minutes * HIGH, 0.2), 1)
        ),
        basis=history.basis,
        budget=budget_fit(db, session, high),
        execution=execution,
        note=too_few_tests_note(len(shape.tests)),
    )


def too_few_tests_note(tests: int) -> Optional[str]:
    """Said before the run, since a comparison of two such runs can only answer too_few_tests."""
    if tests >= noise.MIN_TESTS:
        return None
    return (
        f"With {tests} tests, comparing this run with another can never show a change. "
        f"Add tests until there are at least {noise.MIN_TESTS} before the baseline run."
    )
