"""CRUD for stored metric results (``metric_result``), the one store of verdicts.

Rows are never edited one by one: an evaluation replaces every row of the metrics it ran on
one subject, so a re-scored turn or result never leaves stale units behind. The only update
is a human override of a metric's combined verdict.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import and_, cast, false, func, insert, literal, not_, or_, select
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricEntryKey, MetricResultLevel
from rhesis.backend.app.utils.crud_utils import bulk_delete, bulk_update


@dataclass(frozen=True)
class SubjectKey:
    """What one evaluation judged: a test result, or a production turn or conversation.

    A production key is ``(project_id, trace_id, subject_span_id)``: the turn's root span id,
    or None for the conversation-phase results of the whole trace. The project is part of it
    because a trace id is unique only within one."""

    test_result_id: Optional[uuid.UUID] = None
    trace_id: Optional[str] = None
    subject_span_id: Optional[str] = None
    project_id: Optional[uuid.UUID] = None

    @classmethod
    def for_test_result(cls, test_result_id: uuid.UUID) -> "SubjectKey":
        return cls(test_result_id=test_result_id)

    @classmethod
    def for_trace(
        cls, project_id: Any, trace_id: str, subject_span_id: Optional[str]
    ) -> "SubjectKey":
        return cls(trace_id=trace_id, subject_span_id=subject_span_id, project_id=project_id)

    def criteria(self) -> List[Any]:
        table = models.MetricResult
        if self.test_result_id:
            return [table.test_result_id == self.test_result_id]
        subject = (
            table.subject_span_id.is_(None)
            if self.subject_span_id is None
            else table.subject_span_id == self.subject_span_id
        )
        return [
            *live_scoring(),
            table.project_id == self.project_id,
            table.trace_id == self.trace_id,
            subject,
        ]


def live_scoring(table=None) -> List[Any]:
    """Rows of live production scoring: no test result, no run."""
    table = table or models.MetricResult
    return [table.test_result_id.is_(None), table.test_run_id.is_(None)]


@dataclass(frozen=True)
class MetricMatch:
    """Which metrics' results a re-score replaces: by metric id, and by name only for rows
    and entries stored without an id. A renamed metric is still found by its id, and of two
    metrics sharing a name only the re-scored one is."""

    ids: frozenset = frozenset()
    names: frozenset = frozenset()

    def criteria(self) -> Any:
        table = models.MetricResult
        return or_(
            table.metric_id.in_([uuid.UUID(str(i)) for i in self.ids]),
            and_(table.metric_id.is_(None), table.metric_name.in_([n for n in self.names if n])),
        )

    def matches(self, name: str, entry: Any) -> bool:
        """Whether a stored JSON entry ``name`` belongs to one of these metrics."""
        metric_id = entry.get(MetricEntryKey.METRIC_ID.value) if isinstance(entry, dict) else None
        return str(metric_id) in self.ids if metric_id else name in self.names


def replace_metric_rows(
    db: Session, key: SubjectKey, match: MetricMatch, rows: Sequence[Dict[str, Any]]
) -> int:
    """Replace the rows of the ``match`` metrics on ``key`` with ``rows``, leaving the rows of
    other metrics, same-named ones included. Returns the number of rows written."""
    bulk_delete(
        db, models.MetricResult, [*key.criteria(), match.criteria()], synchronize_session=False
    )
    if rows:
        db.execute(insert(models.MetricResult), list(rows))
    return len(rows)


def delete_trace_rows_of_metrics(
    db: Session,
    project_id: Any,
    trace_id: str,
    match: MetricMatch,
    keep: Iterable[Optional[str]],
) -> None:
    """Delete the ``match`` metrics' production rows of a trace, except on the subjects in
    ``keep`` (a turn's root span id, or None for the conversation)."""
    table = models.MetricResult
    kept = list(keep)
    spans = [s for s in kept if s is not None]
    keep_subject = or_(
        table.subject_span_id.in_(spans),
        table.subject_span_id.is_(None) if None in kept else false(),
    )
    bulk_delete(
        db,
        table,
        [
            *live_scoring(table),
            table.project_id == project_id,
            table.trace_id == trace_id,
            match.criteria(),
            not_(keep_subject),
        ],
        synchronize_session=False,
    )


def replace_results(
    db: Session,
    key: SubjectKey,
    metric_names: Optional[Iterable[str]],
    rows: Sequence[Dict[str, Any]],
) -> int:
    """Replace the stored rows of ``metric_names`` on ``key`` with ``rows``, in the caller's
    transaction; ``None`` replaces every row on ``key``. Every row carries its own
    ``organization_id`` and ``project_id``: a Core insert skips the stamping listener.
    Returns the number of rows written."""
    names = None if metric_names is None else sorted(set(metric_names))
    if names != []:
        criteria = key.criteria()
        if names is not None:
            criteria.append(models.MetricResult.metric_name.in_(names))
        bulk_delete(db, models.MetricResult, criteria, synchronize_session=False)
    if rows:
        db.execute(insert(models.MetricResult), list(rows))
    return len(rows)


def _live_rows(statement, table=None):
    """``statement`` narrowed to live rows: a test result's row counts only while the result
    and its test are live, as in ``v_metric_stats``."""
    table = table or models.MetricResult
    result, test = models.TestResult, models.Test
    return (
        statement.outerjoin(
            result, and_(result.id == table.test_result_id, result.deleted_at.is_(None))
        )
        .outerjoin(test, and_(test.id == result.test_id, test.deleted_at.is_(None)))
        .where(
            table.deleted_at.is_(None),
            or_(table.test_result_id.is_(None), test.id.isnot(None)),
        )
    )


#: The most rows the trace view reads for one trace.
MAX_TRACE_RESULTS = 2000


#: Groups live scoring's rows of a trace as one evaluation, apart from any test result's.
_LIVE_GROUP = uuid.UUID(int=0)


def _metric_key(table):
    """A row's metric, as the unique key reads it (``RESULT_METRIC_KEY``)."""
    by_name = cast(func.md5(literal("metric:") + table.metric_name), PG_UUID(as_uuid=True))
    return func.coalesce(table.metric_id, by_name)


def _evaluation(table):
    """Which evaluation wrote a row: its test result, or live scoring."""
    return func.coalesce(table.test_result_id, _LIVE_GROUP)


def _newest_evaluations(project_id: uuid.UUID, trace_id: str):
    """``(metric key, evaluation)`` of the newest live evaluation of ``trace_id`` with each
    metric: a later run or re-score supersedes an earlier one."""
    table = models.MetricResult
    key = _metric_key(table)
    statement = (
        select(key.label("metric_key"), _evaluation(table).label("evaluation"))
        .where(
            table.project_id == project_id,
            table.trace_id == trace_id,
            table.level == MetricResultLevel.METRIC.value,
        )
        .distinct(key)
        .order_by(key, table.occurred_at.desc(), _evaluation(table).desc())
    )
    return _live_rows(statement).subquery()


def results_for_trace(db: Session, project_id: uuid.UUID, trace_id: str) -> List[Any]:
    """The live rows about one trace for the trace view: for each metric, the rows of the
    newest evaluation that judged it. At most ``MAX_TRACE_RESULTS``."""
    table = models.MetricResult
    newest = _newest_evaluations(project_id, trace_id)
    is_newest = select(newest.c.evaluation).where(
        newest.c.metric_key == _metric_key(table),
        newest.c.evaluation == _evaluation(table),
    )
    statement = select(table).where(
        table.project_id == project_id, table.trace_id == trace_id, is_newest.exists()
    )
    return list(
        db.execute(
            _live_rows(statement)
            .order_by(table.metric_name, table.level, table.unit_index)
            .limit(MAX_TRACE_RESULTS)
        ).scalars()
    )


def results_for_test_results(
    db: Session, test_result_ids: Sequence[uuid.UUID]
) -> Dict[uuid.UUID, List[Any]]:
    """Live rows per test result, for test result responses."""
    if not test_result_ids:
        return {}
    table = models.MetricResult
    rows = db.execute(
        select(table)
        .where(table.test_result_id.in_(list(test_result_ids)), table.deleted_at.is_(None))
        .order_by(table.metric_name, table.level, table.unit_index)
    ).scalars()
    found: Dict[uuid.UUID, List[Any]] = {}
    for row in rows:
        found.setdefault(row.test_result_id, []).append(row)
    return found


def metric_rows(db: Session, key: SubjectKey) -> List[Any]:
    """The live rows of one subject, combined rows and units, in a stable order."""
    table = models.MetricResult
    return list(
        db.execute(
            select(table)
            .where(*key.criteria(), table.deleted_at.is_(None))
            .order_by(table.metric_name, table.level, table.unit_index)
        ).scalars()
    )


def set_metric_override(db: Session, row_id: uuid.UUID, values: Dict[str, Any]) -> None:
    """Write a reviewer's override (verdict, override record, details) on one combined row."""
    table = models.MetricResult
    bulk_update(db, table, [table.id == row_id], values, synchronize_session=False)


def metric_names_by_id(db: Session, ids: Iterable[Any]) -> Dict[str, str]:
    """The name of each of ``ids`` that is a live metric in scope, by id as text."""
    wanted = []
    for value in set(ids):
        try:
            wanted.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    if not wanted:
        return {}
    rows = db.execute(
        select(models.Metric.id, models.Metric.name).where(
            models.Metric.id.in_(wanted), models.Metric.deleted_at.is_(None)
        )
    ).all()
    return {str(metric_id): name for metric_id, name in rows}


def metric_ids_by_name(db: Session, names: Iterable[str]) -> Dict[str, uuid.UUID]:
    """The metric id for each name that names exactly one metric in scope."""
    names = list(set(names))
    if not names:
        return {}
    rows = db.execute(
        select(models.Metric.id, models.Metric.name).where(
            models.Metric.name.in_(names), models.Metric.deleted_at.is_(None)
        )
    ).all()
    ids: Dict[str, List[uuid.UUID]] = {}
    for metric_id, name in rows:
        ids.setdefault(name, []).append(metric_id)
    return {name: found[0] for name, found in ids.items() if len(found) == 1}


def fill_test_result_trace(
    db: Session, test_result_id: uuid.UUID, organization_id: Any, project_id: Any, trace_id: str
) -> List[uuid.UUID]:
    """Set ``trace_id`` on a test result's rows written before its trace was linked."""
    table = models.MetricResult
    return bulk_update(
        db,
        table,
        [
            table.test_result_id == test_result_id,
            table.organization_id == organization_id,
            table.project_id == project_id,
            table.trace_id.is_(None),
        ],
        {"trace_id": trace_id},
        synchronize_session=False,
    )


def unresolved_units(
    db: Session, test_result_id: uuid.UUID, trace_id: str
) -> List[Tuple[uuid.UUID, str]]:
    """``(row id, span id)`` of a test result's unit rows in ``trace_id`` whose span row
    isn't known yet."""
    table = models.MetricResult
    rows = db.execute(
        select(table.id, table.unit_span_id).where(
            table.test_result_id == test_result_id,
            table.level == MetricResultLevel.UNIT.value,
            table.trace_id == trace_id,
            table.span_row_id.is_(None),
            table.unit_span_id.isnot(None),
        )
    ).all()
    return [(row_id, span_id) for row_id, span_id in rows]


def set_span_rows(db: Session, span_rows: Dict[uuid.UUID, uuid.UUID]) -> int:
    """Hang each unit row (by id) off its span row; a handful per test result."""
    table = models.MetricResult
    for row_id, span_row_id in span_rows.items():
        bulk_update(
            db, table, [table.id == row_id], {"span_row_id": span_row_id}, synchronize_session=False
        )
    return len(span_rows)
