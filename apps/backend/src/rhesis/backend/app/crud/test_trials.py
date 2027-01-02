"""The one outcome of each test that a run played more than once.

Every reader counts a run's tests through here, so that the runs list, the run page and
the reports agree. Tests played once are never returned: their results count as they are.
"""

import uuid
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import Integer, case, cast, func, tuple_
from sqlalchemy.orm import Session, aliased

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricResultLevel
from rhesis.backend.app.outcomes import Execution, Outcome, Verdict, outcome_of

TestInRun = Tuple[uuid.UUID, uuid.UUID]


def planned_tests(attributes: Optional[dict]) -> int:
    """How many tests a run plays. Its ``total_tests`` counts every trial."""
    attributes = attributes or {}
    return int(attributes.get("tests") or attributes.get("total_tests") or 0)


def planned_tests_expression(run=models.TestRun):
    """:func:`planned_tests` in SQL, NULL when the run does not say."""
    return cast(
        func.coalesce(run.attributes["tests"].astext, run.attributes["total_tests"].astext),
        Integer,
    )


def result_outcome(execution: str, verdict: Optional[str]) -> Outcome:
    """``outcome_of`` for a stored row, whatever it holds."""
    try:
        return outcome_of(Execution(execution), Verdict(verdict) if verdict else None)
    except ValueError:
        return Outcome.PENDING  # one odd row must not take a whole list of runs down


def get_trials(
    db: Session, test_run_ids: Iterable, organization_id: Optional[str] = None
) -> Dict[TestInRun, List[Outcome]]:
    """``(run id, test id)`` to the outcome of each trial, in order, for tests with several.

    A trial can hold more than one result (a retried write); the newest one counts.
    """
    result = models.TestResult
    filters = [result.test_run_id.in_(list(test_run_ids)), result.test_id.isnot(None)]
    if organization_id:
        filters.append(result.organization_id == organization_id)
    repeated = (
        db.query(result.test_run_id, result.test_id)
        .filter(*filters, result.trial_index > 0)
        .distinct()
        .all()
    )
    if not repeated:
        return {}
    wanted = {tuple(row) for row in repeated}
    rows = (
        db.query(
            result.test_run_id,
            result.test_id,
            result.trial_index,
            result.execution,
            result.verdict,
        )
        .filter(
            *filters,
            result.test_run_id.in_({run_id for run_id, _ in wanted}),
            result.test_id.in_({test_id for _, test_id in wanted}),
        )
        .order_by(result.created_at, result.id)
        .all()
    )
    newest: Dict[TestInRun, Dict[int, Outcome]] = defaultdict(dict)
    for run_id, test_id, trial, execution, verdict in rows:
        if (run_id, test_id) in wanted:
            newest[(run_id, test_id)][trial] = result_outcome(execution, verdict)
    return {
        key: [trials[trial] for trial in sorted(trials)]
        for key, trials in newest.items()
        if len(trials) > 1
    }


def get_trial_numbers(
    db: Session, test_run_id: uuid.UUID, organization_id: Optional[str] = None
) -> Dict[str, int]:
    """Result id to its ``trial_index``, for every result of a run."""
    result = models.TestResult
    query = db.query(result.id, result.trial_index).filter(result.test_run_id == test_run_id)
    if organization_id:
        query = query.filter(result.organization_id == organization_id)
    return {str(result_id): trial for result_id, trial in query.all()}


def is_mixed(trials: Sequence[Outcome]) -> bool:
    """Whether some trials passed and others failed."""
    return Outcome.PASS in trials and Outcome.FAIL in trials


def _extra_rows(db: Session, row_id, partition: Sequence, outcome_rank, source):
    """Ids of all rows but the one that settles each ``partition``: of the newest row per
    trial, the one with the most telling outcome (see ``outcome_of_trials``), and the newest of
    those."""
    result = models.TestResult
    newest = (
        source.with_entities(
            row_id.label("row_id"),
            *(column.label(f"part_{i}") for i, column in enumerate(partition)),
            outcome_rank.label("outcome_rank"),
            result.trial_index.label("trial_index"),
            func.row_number()
            .over(
                partition_by=[*partition, result.trial_index],
                order_by=[result.created_at.desc(), result.id.desc()],
            )
            .label("age"),
        )
    ).subquery()
    settled = func.row_number().over(
        partition_by=[newest.c[f"part_{i}"] for i in range(len(partition))],
        order_by=[
            case((newest.c.age == 1, 0), else_=1),
            newest.c.outcome_rank,
            newest.c.trial_index.desc(),
        ],
    )
    ranked = db.query(newest.c.row_id, settled.label("place")).subquery()
    return db.query(ranked.c.row_id).filter(ranked.c.place > 1)


def _of_repeated_tests(db: Session, query, organization_id: Optional[str]):
    """``query`` over test results, kept to tests a run played several times."""
    result, again = models.TestResult, aliased(models.TestResult)
    repeated = db.query(again.test_run_id, again.test_id).filter(again.trial_index > 0)
    if organization_id:
        query = query.filter(result.organization_id == organization_id)
        repeated = repeated.filter(again.organization_id == organization_id)
    return query.filter(tuple_(result.test_run_id, result.test_id).in_(repeated))


def extra_results(db: Session, organization_id: Optional[str] = None):
    """Query of the test result ids to leave out so that each test counts once per run."""
    result = models.TestResult
    passed_or_failed = result.execution == Execution.OK.value
    rank = case(
        (passed_or_failed & (result.verdict == Verdict.FAIL.value), 0),
        (passed_or_failed & (result.verdict == Verdict.PASS.value), 1),
        (result.execution == Execution.ERROR.value, 2),
        (result.verdict == Verdict.INCONCLUSIVE.value, 3),
        (result.execution == Execution.CANCELLED.value, 4),
        else_=5,
    )
    rows = _of_repeated_tests(db, db.query(result), organization_id)
    return _extra_rows(db, result.id, (result.test_run_id, result.test_id), rank, rows)


def extra_metric_results(db: Session, organization_id: Optional[str] = None):
    """The same for metric results: each metric of a test counts once per run."""
    result, metric = models.TestResult, models.MetricResult
    rank = case(
        (metric.is_successful.is_(False), 0),
        (metric.is_successful.is_(True), 1),
        (metric.errored.is_(True), 2),
        (metric.not_applicable.is_(False), 3),
        else_=4,
    )
    rows = _of_repeated_tests(
        db,
        db.query(metric)
        .join(result, result.id == metric.test_result_id)
        .filter(metric.level == MetricResultLevel.METRIC.value),
        organization_id,
    )
    partition = (result.test_run_id, result.test_id, metric.metric_name)
    return _extra_rows(db, metric.id, partition, rank, rows)
