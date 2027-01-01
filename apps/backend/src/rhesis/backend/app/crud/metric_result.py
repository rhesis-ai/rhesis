"""CRUD for stored metric results (``metric_result``).

Rows are never edited one by one: an evaluation replaces every row of the metrics it ran on
one subject, so a re-scored turn or result never leaves stale units behind. The only update
is a human override of a metric's combined verdict.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import and_, exists, false, insert, not_, or_, select
from sqlalchemy.orm import Session, aliased

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricEntryKey, MetricResultLevel, MetricResultSource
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

    @property
    def source(self) -> MetricResultSource:
        return MetricResultSource.TEST if self.test_result_id else MetricResultSource.TRACE

    def criteria(self) -> List[Any]:
        table = models.MetricResult
        if self.test_result_id:
            return [
                table.source == MetricResultSource.TEST.value,
                table.test_result_id == self.test_result_id,
            ]
        subject = (
            table.subject_span_id.is_(None)
            if self.subject_span_id is None
            else table.subject_span_id == self.subject_span_id
        )
        return [
            table.source == MetricResultSource.TRACE.value,
            table.project_id == self.project_id,
            table.trace_id == self.trace_id,
            subject,
        ]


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
            table.source == MetricResultSource.TRACE.value,
            table.project_id == project_id,
            table.trace_id == trace_id,
            match.criteria(),
            not_(keep_subject),
        ],
        synchronize_session=False,
    )


def move_trace_rows(
    db: Session, project_id: Any, source_trace_id: str, target_trace_id: str
) -> None:
    """Move a trace's rows to the trace its spans moved to.

    Where both have a result of one metric for the same subject, as for the whole
    conversation, the target's stays."""
    table, stored = models.MetricResult, aliased(models.MetricResult)
    of_source = [table.project_id == project_id, table.trace_id == source_trace_id]
    in_target = exists(
        select(stored.id).where(
            stored.project_id == project_id,
            stored.trace_id == target_trace_id,
            stored.source == MetricResultSource.TRACE.value,
            stored.metric_name == table.metric_name,
            stored.subject_span_id.is_not_distinct_from(table.subject_span_id),
        )
    )
    bulk_delete(
        db,
        table,
        [*of_source, table.source == MetricResultSource.TRACE.value, in_target],
        synchronize_session=False,
    )
    bulk_update(db, table, of_source, {"trace_id": target_trace_id}, synchronize_session=False)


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
    """``statement`` narrowed to live rows: a test row counts only while its test result and
    its test are live, as in ``v_metric_stats``."""
    table = table or models.MetricResult
    result, test = models.TestResult, models.Test
    return (
        statement.outerjoin(
            result, and_(result.id == table.test_result_id, result.deleted_at.is_(None))
        )
        .outerjoin(test, and_(test.id == result.test_id, test.deleted_at.is_(None)))
        .where(
            table.deleted_at.is_(None),
            or_(table.source == MetricResultSource.TRACE.value, test.id.isnot(None)),
        )
    )


#: The most rows the trace view reads for one trace.
MAX_TRACE_RESULTS = 2000


def _latest_test_results(project_id: uuid.UUID, trace_id: str):
    """``(metric_name, test_result_id)`` of the newest live test result that judged
    ``trace_id`` with each metric: a re-scored run supersedes the run it re-scored."""
    table = models.MetricResult
    statement = (
        select(table.metric_name, table.test_result_id)
        .where(
            table.project_id == project_id,
            table.trace_id == trace_id,
            table.source == MetricResultSource.TEST.value,
            table.level == MetricResultLevel.METRIC.value,
        )
        .distinct(table.metric_name)
        .order_by(table.metric_name, table.occurred_at.desc(), table.test_result_id.desc())
    )
    return _live_rows(statement).subquery()


def results_for_trace(db: Session, project_id: uuid.UUID, trace_id: str) -> List[Any]:
    """The live rows about one trace for the trace view: production rows, and of test rows
    only the newest test result's per metric. At most ``MAX_TRACE_RESULTS``."""
    table = models.MetricResult
    latest = _latest_test_results(project_id, trace_id)
    newest = select(latest.c.test_result_id).where(
        latest.c.metric_name == table.metric_name,
        latest.c.test_result_id == table.test_result_id,
    )
    statement = select(table).where(
        table.project_id == project_id,
        table.trace_id == trace_id,
        or_(table.source == MetricResultSource.TRACE.value, newest.exists()),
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


def set_metric_override(
    db: Session,
    key: SubjectKey,
    metric_name: str,
    is_successful: Optional[bool],
    automated_success: Optional[bool],
    has_override: bool,
    not_applicable: bool,
) -> List[uuid.UUID]:
    """Mirror a reviewer's override of one metric's verdict on its combined row."""
    table = models.MetricResult
    return bulk_update(
        db,
        table,
        [
            *key.criteria(),
            table.level == MetricResultLevel.METRIC.value,
            table.metric_name == metric_name,
        ],
        {
            "is_successful": is_successful,
            "automated_success": automated_success,
            "has_override": has_override,
            "not_applicable": not_applicable,
        },
        synchronize_session=False,
    )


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
            table.source == MetricResultSource.TEST.value,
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
