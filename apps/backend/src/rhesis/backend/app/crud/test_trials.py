"""The one outcome of each test that a run played more than once.

Every reader counts a run's tests through here, so that the runs list, the run page and
the reports agree. Tests played once are never returned: their results count as they are.
"""

import uuid
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import Integer, any_, case, cast, func, or_
from sqlalchemy.dialects.postgresql import ARRAY, UUID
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
    run_ids = runs_with_trials(db, test_run_ids, organization_id)
    if not run_ids:
        return {}
    result = models.TestResult
    rows = (
        db.query(
            result.test_run_id,
            result.test_id,
            result.trial_index,
            result.execution,
            result.verdict,
        )
        .filter(result.test_run_id.in_(run_ids), result.test_id.isnot(None))
        .order_by(result.created_at, result.id)
    )
    newest: Dict[TestInRun, Dict[int, Outcome]] = defaultdict(dict)
    for run_id, test_id, trial, execution, verdict in rows:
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


def _outcome_rank():
    """The order of ``outcome_of_trials``, in SQL."""
    result = models.TestResult
    passed_or_failed = result.execution == Execution.OK.value
    return case(
        (passed_or_failed & (result.verdict == Verdict.FAIL.value), 0),
        (passed_or_failed & (result.verdict == Verdict.PASS.value), 1),
        (result.execution == Execution.ERROR.value, 2),
        (result.verdict == Verdict.INCONCLUSIVE.value, 3),
        (result.execution == Execution.CANCELLED.value, 4),
        else_=5,
    )


def _placed(db: Session, query, partition: Sequence, outcome_rank, **columns):
    """``query``'s ``columns`` with each row's ``place`` in its ``partition``. First is the row
    that settles it: of the newest row per trial, the one with the most telling outcome (see
    ``outcome_of_trials``), and the newest of those. ``repeated`` says whether the run played the
    test more than once; only then does the place matter.

    One pass over the rows: with a join, Postgres can compare every row with every other.
    """
    result = models.TestResult
    parts = {f"part_{i}": column for i, column in enumerate(partition)}
    of_test = [result.test_run_id, result.test_id]
    rows = query.with_entities(
        *(column.label(name) for name, column in {**columns, **parts}.items()),
        outcome_rank.label("outcome_rank"),
        result.trial_index.label("trial_index"),
        (
            result.test_id.isnot(None)
            & (func.max(result.trial_index).over(partition_by=of_test) > 0)
        ).label("repeated"),
        func.row_number()
        .over(
            partition_by=[*partition, result.trial_index],
            order_by=[result.created_at.desc(), result.id.desc()],
        )
        .label("age"),
    ).subquery()
    place = func.row_number().over(
        partition_by=[rows.c[name] for name in parts],
        order_by=[
            case((rows.c.age == 1, 0), else_=1),
            rows.c.outcome_rank,
            rows.c.trial_index.desc(),
        ],
    )
    return db.query(
        *(rows.c[name] for name in columns), rows.c.repeated, place.label("place")
    ).subquery()


def _in_runs_with_trials(
    db: Session, query, organization_id: Optional[str], test_run_ids: Optional[Iterable]
):
    result, again = models.TestResult, aliased(models.TestResult)
    repeated = db.query(again.test_run_id).filter(again.trial_index > 0)
    if organization_id:
        query = query.filter(result.organization_id == organization_id)
        repeated = repeated.filter(again.organization_id == organization_id)
    if test_run_ids is not None:
        repeated = repeated.filter(again.test_run_id.in_(list(test_run_ids)))
    # An array, so that it is read once and never joined row by row.
    runs = func.array(repeated.distinct().scalar_subquery(), type_=ARRAY(UUID(as_uuid=True)))
    return query.filter(result.test_run_id == any_(runs))


def extra_results(
    db: Session, organization_id: Optional[str] = None, test_run_ids: Optional[Iterable] = None
):
    """Query of the test result ids to leave out so that each test counts once per run."""
    result = models.TestResult
    rows = _in_runs_with_trials(db, db.query(result), organization_id, test_run_ids)
    partition = (result.test_run_id, result.test_id)
    placed = _placed(db, rows, partition, _outcome_rank(), row_id=result.id)
    return db.query(placed.c.row_id).filter(placed.c.repeated, placed.c.place > 1)


def extra_metric_results(
    db: Session, organization_id: Optional[str] = None, test_run_ids: Optional[Iterable] = None
):
    """The same for metric results: each metric of a test counts once per run."""
    result, metric = models.TestResult, models.MetricResult
    rank = case(
        (metric.is_successful.is_(False), 0),
        (metric.is_successful.is_(True), 1),
        (metric.errored.is_(True), 2),
        (metric.not_applicable.is_(False), 3),
        else_=4,
    )
    rows = _in_runs_with_trials(
        db,
        # Outer, as a trial without metrics still says the test was repeated.
        db.query(result).outerjoin(
            metric,
            (metric.test_result_id == result.id) & (metric.level == MetricResultLevel.METRIC.value),
        ),
        organization_id,
        test_run_ids,
    )
    partition = (result.test_run_id, result.test_id, metric.metric_name)
    placed = _placed(db, rows, partition, rank, row_id=metric.id)
    return db.query(placed.c.row_id).filter(
        placed.c.row_id.isnot(None), placed.c.repeated, placed.c.place > 1
    )


def runs_with_trials(
    db: Session, test_run_ids: Iterable, organization_id: Optional[str] = None
) -> List[uuid.UUID]:
    """The runs among ``test_run_ids`` that played a test more than once."""
    result = models.TestResult
    query = db.query(result.test_run_id).filter(
        result.test_run_id.in_(list(test_run_ids)), result.trial_index > 0
    )
    if organization_id:
        query = query.filter(result.organization_id == organization_id)
    return [run_id for (run_id,) in query.distinct()]


def settled_results(db: Session, test_run_ids: Iterable, organization_id: Optional[str] = None):
    """Subquery of ``test_run_id``, ``execution`` and ``verdict``, one row per test and run."""
    result = models.TestResult
    query = db.query(result).filter(result.test_run_id.in_(list(test_run_ids)))
    if organization_id:
        query = query.filter(result.organization_id == organization_id)
    placed = _placed(
        db,
        query,
        (result.test_run_id, result.test_id),
        _outcome_rank(),
        test_run_id=result.test_run_id,
        execution=result.execution,
        verdict=result.verdict,
    )
    return (
        db.query(placed.c.test_run_id, placed.c.execution, placed.c.verdict)
        .filter(or_(~placed.c.repeated, placed.c.place == 1))
        .subquery()
    )
