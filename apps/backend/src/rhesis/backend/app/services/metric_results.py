"""Store an evaluation's ``metrics`` dict as ``metric_result`` rows, and read it back.

One ``metric`` row per entry (its combined verdict) and one ``unit`` row per entry in its
``spans``. The rows are the only store: the drawer, API, grid, insights and trace view all
read them, and ``entries_of`` gives the API back the dict shape it always returned.

Values a row can't hold (a turn out of range, an over-long trace id, a verdict that isn't a
bool, text with a NUL byte) are normalised, so one odd unit never costs a subject its rows.
A write that still fails raises, in the caller's transaction, since nothing else keeps the
verdicts.
"""

import json
import logging
import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple
from uuid import UUID

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import (
    CARRIED_FROM_KEY,
    RESULT_VERDICT_RANK,
    MetricEntryKey,
    MetricResultLevel,
    MetricResultSource,
    ResultVerdict,
)
from rhesis.backend.app.crud.metric_result import (
    SubjectKey,
    drop_carried_overrides,
    fill_test_result_trace,
    metric_ids_by_name,
    metric_names_by_id,
    metric_rows,
    overrides_on_subject,
    replace_results,
    results_for_test_results,
    results_for_trace,
    set_metric_override,
    set_span_rows,
    unresolved_units,
)
from rhesis.backend.app.crud.telemetry import (
    first_trace_id_of_test_result,
    span_row_ids,
    trace_ids_of_test_results,
)
from rhesis.backend.app.crud.test_result import scope_of_test_result
from rhesis.backend.app.schemas.metric_result import (
    MetricResultRead,
    SpanCitation,
    valid_relevant_spans,
)

logger = logging.getLogger(__name__)

#: The ``turn`` target's value in stored results.
TURN_TARGET = "turn"

#: Key of a reviewer's override inside a stored metric entry, and what it kept.
OVERRIDE_KEY = "override"
ORIGINAL_VALUE_KEY = "original_value"
ORIGINAL_ERROR_KEY = "original_error"
#: Key of the metrics dict inside a test result's ``test_metrics`` in the API.
METRICS_KEY = "metrics"
#: Longest span id a row stores (OpenTelemetry span ids are 16 hex characters).
_SPAN_ID_LENGTH = 16
#: Longest trace id a row stores (OpenTelemetry trace ids are 32 hex characters).
_TRACE_ID_LENGTH = 32
#: The largest unit index the column holds.
_MAX_UNIT_INDEX = 32767

#: Entry keys a combined row keeps in columns; the rest of an entry goes to ``details``.
_ENTRY_COLUMNS = frozenset(
    {
        MetricEntryKey.IS_SUCCESSFUL,
        MetricEntryKey.NOT_APPLICABLE,
        MetricEntryKey.SCORE,
        MetricEntryKey.REASON,
        MetricEntryKey.TARGET,
        MetricEntryKey.METRIC_ID,
        MetricEntryKey.MEASURED,
        MetricEntryKey.EXPECTED,
        MetricEntryKey.RELEVANT_SPANS,
        MetricEntryKey.SPANS,
        OVERRIDE_KEY,
    }
)
#: Unit keys a unit row keeps in columns. Its span, name and turn stay in ``details`` too,
#: so the unit reads back exactly as it was written.
_UNIT_COLUMNS = frozenset(
    {
        MetricEntryKey.IS_SUCCESSFUL,
        MetricEntryKey.SCORE,
        MetricEntryKey.REASON,
        MetricEntryKey.MEASURED,
        MetricEntryKey.EXPECTED,
        MetricEntryKey.RELEVANT_SPANS,
    }
)


@dataclass(frozen=True)
class Subject:
    """What one evaluation judged, and the facts every row about it shares."""

    key: SubjectKey
    organization_id: UUID
    project_id: Optional[UUID]
    occurred_at: datetime
    test_run_id: Optional[UUID] = None
    trace_id: Optional[str] = None
    span_row_id: Optional[UUID] = None
    """The span row the combined rows hang off; production only."""
    environment: Optional[str] = None


def _score(value: Any) -> Tuple[Optional[float], Optional[str]]:
    """A numeric score, or a categorical one as its label. A bool is neither."""
    if isinstance(value, bool) or value is None:
        return None, None
    if isinstance(value, (int, float)):
        return _number(value), None
    return None, _text(value)


def _text(value: Any) -> Optional[str]:
    """Text a column can hold: Postgres refuses a NUL byte."""
    if value is None:
        return None
    return (value if isinstance(value, str) else str(value)).replace("\x00", "")


def _verdict(value: Any) -> Optional[bool]:
    """A verdict is a bool; anything else reads as no verdict."""
    return value if isinstance(value, bool) else None


def _json(value: Any) -> Any:
    """A value JSONB holds, or None: no NaN or infinity, and nothing json can't write."""
    if value is None:
        return None
    try:
        text = json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        return None
    return None if "\\u0000" in text else value


def _number(value: Any) -> Optional[float]:
    return float(value) if math.isfinite(value) else None


def _as_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    return None


def override_state(entry: Mapping[str, Any]) -> Tuple[Optional[bool], bool]:
    """``(automated_success, has_override)`` of a stored entry, as ``v_metric_stats`` read it.
    A metric that errored has no automated verdict."""
    override = entry.get(OVERRIDE_KEY)
    has_override = isinstance(override, dict) and bool(override)
    if entry_error(entry):
        return None, has_override
    automated = _verdict(entry.get(MetricEntryKey.IS_SUCCESSFUL))
    if has_override and ORIGINAL_VALUE_KEY in override:
        original = _as_bool(override[ORIGINAL_VALUE_KEY])
        automated = automated if original is None else original
    return automated, has_override


def entry_error(entry: Mapping[str, Any]) -> Any:
    """Why the metric could not judge, if it couldn't: the rule ``classify_metrics`` uses. An
    entry with an error has no verdict of its own, and an override keeps the error inside."""
    override = entry.get(OVERRIDE_KEY)
    kept = override.get(ORIGINAL_ERROR_KEY) if isinstance(override, dict) else None
    return entry.get(MetricEntryKey.ERROR) or kept


def effective_verdict(entry: Mapping[str, Any]) -> Optional[bool]:
    """The entry's verdict: none for a metric that errored, unless a reviewer gave one."""
    _, has_override = override_state(entry)
    if entry_error(entry) and not has_override:
        return None
    return _verdict(entry.get(MetricEntryKey.IS_SUCCESSFUL))


def _relevant_spans(value: Any) -> Optional[List[Dict[str, Any]]]:
    """Citations a row can hold: the items that read as spans, else None."""
    kept = valid_relevant_spans(value)
    return _json([span.model_dump() for span in kept]) if kept else None


def _details(entry: Mapping[str, Any], columns: frozenset) -> Optional[Dict[str, Any]]:
    rest = {key: value for key, value in entry.items() if key not in columns}
    return _json(rest) if rest else None


def _verdict_values(entry: Mapping[str, Any]) -> Dict[str, Any]:
    score, label = _score(entry.get(MetricEntryKey.SCORE))
    return {
        "is_successful": _verdict(entry.get(MetricEntryKey.IS_SUCCESSFUL)),
        "not_applicable": entry.get(MetricEntryKey.NOT_APPLICABLE) is True,
        "score": score,
        "score_label": label,
        "reason": _text(entry.get(MetricEntryKey.REASON)) or None,
        "measured": _json(entry.get(MetricEntryKey.MEASURED)),
        "expected": _json(entry.get(MetricEntryKey.EXPECTED)),
        "relevant_spans": _relevant_spans(entry.get(MetricEntryKey.RELEVANT_SPANS)),
    }


def _base(subject: Subject, name: str, metric_id: Optional[UUID]) -> Dict[str, Any]:
    return {
        "organization_id": subject.organization_id,
        "project_id": subject.project_id,
        "source": (
            MetricResultSource.TEST if subject.key.test_result_id else MetricResultSource.TRACE
        ).value,
        "metric_id": metric_id,
        "metric_name": _text(name),
        "test_result_id": subject.key.test_result_id,
        "test_run_id": subject.test_run_id,
        "subject_span_id": subject.key.subject_span_id,
        "environment": subject.environment,
        "occurred_at": subject.occurred_at,
    }


def _target(entry: Mapping[str, Any]) -> str:
    # Only a posted result can arrive without a target; the evaluator stamps every other.
    return _text(entry.get(MetricEntryKey.TARGET)) or TURN_TARGET


def _metric_row(subject: Subject, name: str, entry: Mapping[str, Any], metric_id) -> Dict:
    automated, has_override = override_state(entry)
    values = _verdict_values(entry)
    if entry_error(entry):
        # The stored 0.0 is a placeholder; counted, it would pull averages down.
        values.update(score=None, score_label=None)
    return {
        **_base(subject, name, metric_id),
        **values,
        "is_successful": effective_verdict(entry),
        "level": MetricResultLevel.METRIC.value,
        "target": _target(entry),
        "trace_id": subject.trace_id,
        "span_row_id": subject.span_row_id,
        "unit_span_id": None,
        "unit_index": None,
        "span_kind": None,
        "span_name": None,
        "agent_name": None,
        "details": _details(entry, _ENTRY_COLUMNS),
        "automated_success": automated,
        "has_override": has_override,
        "override": _json(entry.get(OVERRIDE_KEY)) if has_override else None,
    }


def _unit_trace_id(subject: Subject, unit: Mapping[str, Any]) -> Optional[str]:
    # The subject's own trace wins: production units are keyed by it, and a test result's is
    # the stored one. A unit's own id only helps a result whose trace isn't linked yet.
    if subject.trace_id or not subject.key.test_result_id:
        return subject.trace_id
    trace_id = unit.get(MetricEntryKey.TRACE_ID)
    return trace_id if isinstance(trace_id, str) and len(trace_id) <= _TRACE_ID_LENGTH else None


def _span_id(unit: Mapping[str, Any]) -> Optional[str]:
    span_id = unit.get(MetricEntryKey.SPAN_ID)
    return span_id if isinstance(span_id, str) and len(span_id) <= _SPAN_ID_LENGTH else None


def _unit_rows(
    subject: Subject,
    name: str,
    entry: Mapping[str, Any],
    metric_id: Optional[UUID],
    span_rows: Mapping[Tuple[Optional[str], str], UUID],
) -> List[Dict[str, Any]]:
    rows, seen = [], set()
    for position, unit in enumerate(_units(entry)):
        index = _unit_index(unit, position, seen, name)
        seen.add(index)
        trace_id, span_id = _unit_trace_id(subject, unit), _span_id(unit)
        rows.append(
            {
                **_base(subject, name, metric_id),
                **_verdict_values(unit),
                "level": MetricResultLevel.UNIT.value,
                "target": _target(entry),
                "trace_id": trace_id,
                # An unresolved span hangs off the subject's root, so its trace's
                # deletion takes it too.
                "span_row_id": (span_rows.get((trace_id, span_id)) if span_id else None)
                or subject.span_row_id,
                "unit_span_id": span_id,
                "unit_index": index,
                "span_kind": _text(unit.get(MetricEntryKey.KIND)),
                "span_name": _text(unit.get(MetricEntryKey.NAME)),
                "agent_name": _text(unit.get(MetricEntryKey.AGENT)) or None,
                "details": _details(unit, _UNIT_COLUMNS),
                "automated_success": None,
                "has_override": False,
                "override": None,
            }
        )
    return rows


def _unit_index(unit: Mapping[str, Any], position: int, taken: set, metric: str) -> int:
    """A turn unit's index is its turn; any other unit's, its place in the judged order. A
    turn out of range, or one already taken, gets the next free index past the units, and
    the oddity is logged rather than the unit dropped."""
    turn = unit.get(MetricEntryKey.TURN)
    if isinstance(turn, bool) or not isinstance(turn, int):
        index = position
    elif 0 <= turn <= _MAX_UNIT_INDEX:
        index = turn
    else:
        logger.warning(f"Metric {metric!r} reported turn {turn}, out of range; kept by position")
        index = position
    if index in taken:
        free = max(taken) + 1
        logger.warning(f"Metric {metric!r} reported turn or unit {index} twice; kept as {free}")
        index = free
    return index


def _units(entry: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    units = entry.get(MetricEntryKey.SPANS)
    return [unit for unit in units if isinstance(unit, dict)] if isinstance(units, list) else []


def stored_entries(metrics: Optional[Mapping[str, Any]]) -> Dict[str, Mapping[str, Any]]:
    """The entries that become rows: those carrying a verdict key, as ``v_metric_stats`` read
    them. An entry without one (a malformed or legacy value) has nothing to count."""
    return {
        name: entry
        for name, entry in (metrics or {}).items()
        if isinstance(entry, dict) and MetricEntryKey.IS_SUCCESSFUL in entry
    }


def build_rows(
    subject: Subject,
    metrics: Optional[Mapping[str, Any]],
    metric_ids: Mapping[str, UUID],
    span_rows: Mapping[Tuple[Optional[str], str], UUID],
    trust_stamped: bool = True,
) -> List[Dict[str, Any]]:
    """The rows for one subject's ``metrics`` dict. A metric id the evaluator stamped on an
    entry is used as is unless ``trust_stamped`` is off (a posted result, whose ids the
    caller wrote); ``metric_ids`` covers the rest."""
    rows: List[Dict[str, Any]] = []
    seen = set()
    for key, entry in stored_entries(metrics).items():
        name = row_name(key, entry)
        stamped = entry.get(MetricEntryKey.METRIC_ID) if trust_stamped else None
        metric_id = stamped or metric_ids.get(key) or metric_ids.get(name)
        metric = str(metric_id) if metric_id else name
        if metric in seen:
            logger.warning(f"Metric {name!r} judged the same subject twice; kept the first")
            continue
        seen.add(metric)
        rows.append(_metric_row(subject, name, entry, metric_id))
        rows.extend(_unit_rows(subject, name, entry, metric_id, span_rows))
    return rows


def row_name(key: str, entry: Mapping[str, Any]) -> str:
    """The metric's own name: the one the entry carries, else the key it was stored under
    (an evaluator numbers same-named metrics' keys; rows keep them apart by id instead)."""
    name = entry.get("name")
    return name if isinstance(name, str) and name.strip() else key


def _resolve_span_rows(
    db: Session, subject: Subject, metrics: Mapping[str, Any]
) -> Dict[Tuple[Optional[str], str], UUID]:
    """One lookup per trace the units sit in: usually one."""
    wanted: Dict[Optional[str], set] = {}
    for entry in stored_entries(metrics).values():
        for unit in _units(entry):
            span_id = _span_id(unit)
            if span_id:
                wanted.setdefault(_unit_trace_id(subject, unit), set()).add(span_id)
    found: Dict[Tuple[Optional[str], str], UUID] = {}
    for trace_id, span_ids in wanted.items():
        if trace_id:
            resolved = span_row_ids(
                db, subject.organization_id, subject.project_id, trace_id, span_ids
            )
            for span_id, row_id in resolved.items():
                found[(trace_id, span_id)] = row_id
    return found


def _ids_by_name(db: Session, metrics: Mapping[str, Any]) -> Dict[str, Any]:
    """Metric ids for results nothing evaluated (posted ones). A posted ``metric_id`` counts
    only when it is a metric in the caller's scope with that entry's name; otherwise the id
    comes from the one metric of that name, if there is exactly one."""
    entries = stored_entries(metrics)
    if not entries:
        return {}
    names = metric_names_by_id(
        db, (entry.get(MetricEntryKey.METRIC_ID) for entry in entries.values())
    )
    own = {key: row_name(key, entry) for key, entry in entries.items()}
    checked = {
        key: entry.get(MetricEntryKey.METRIC_ID)
        for key, entry in entries.items()
        if names.get(str(entry.get(MetricEntryKey.METRIC_ID))) == own[key]
    }
    unchecked = {key: name for key, name in own.items() if key not in checked}
    found = metric_ids_by_name(db, unchecked.values()) if unchecked else {}
    by_key = {key: found[name] for key, name in unchecked.items() if name in found}
    return {**by_key, **checked}


def store_metric_results(
    db: Session,
    subject: Subject,
    metrics: Optional[Mapping[str, Any]],
    metric_ids: Optional[Mapping[str, UUID]] = None,
    *,
    by_name: bool = False,
    replace_all: bool = False,
    fresh: bool = False,
) -> int:
    """Replace the rows of every metric in ``metrics`` on ``subject``, in the caller's
    transaction. A row's metric id is the one the evaluator stamped on its entry, else the
    one ``metric_ids`` gives for its name; ``by_name`` looks up the rest by name, for results
    that never passed through the evaluator. ``replace_all`` drops the subject's rows of
    metrics no longer in ``metrics`` too; a ``fresh`` subject has none to drop. Returns the
    rows written."""
    metrics = metrics or {}
    if not metrics and not replace_all:
        return 0
    metric_ids = dict(metric_ids or {})
    if by_name:
        metric_ids = {**_ids_by_name(db, metrics), **metric_ids}
    span_rows = _resolve_span_rows(db, subject, metrics)
    rows = build_rows(subject, metrics, metric_ids, span_rows, trust_stamped=not by_name)
    names = None if replace_all else {row_name(k, e) for k, e in stored_entries(metrics).items()}
    written = replace_results(db, subject.key, [] if fresh else names, rows)
    _reembed_test_result(db, subject.key.test_result_id, rows)
    return written


def _reembed_test_result(db: Session, test_result_id: Optional[UUID], rows: List[Dict]) -> None:
    """A test result's embedding, queued when the row was saved and before its metric rows
    existed, gains the reasons just written. No embedding pending, nothing to do."""
    if test_result_id is None:
        return
    from rhesis.backend.app.models.mixins import add_to_pending_embedding

    reasons = [r["reason"] for r in rows if r.get("unit_index") is None and r.get("reason")]
    add_to_pending_embedding(db, "TestResult", str(test_result_id), reasons)


def owning_session(obj: Any) -> Optional[Session]:
    """The session ``obj`` is loaded in, or None for a detached or unmapped object."""
    state = sa_inspect(obj, raiseerr=False)
    return state.session if state is not None else None


def _unit_entry(row: Any) -> Dict[str, Any]:
    unit = dict(row.details or {})
    unit[MetricEntryKey.IS_SUCCESSFUL.value] = row.is_successful
    for key, value in (
        (MetricEntryKey.SCORE, row.score if row.score is not None else row.score_label),
        (MetricEntryKey.REASON, row.reason),
        (MetricEntryKey.MEASURED, row.measured),
        (MetricEntryKey.EXPECTED, row.expected),
        (MetricEntryKey.RELEVANT_SPANS, row.relevant_spans),
    ):
        if value is not None:
            unit[key.value] = value
    return unit


def _entry(row: Any, units: List[Any]) -> Dict[str, Any]:
    entry = {**_unit_entry(row), "name": row.metric_name, MetricEntryKey.TARGET.value: row.target}
    entry.setdefault(MetricEntryKey.SCORE.value, None)
    if row.not_applicable:
        entry[MetricEntryKey.NOT_APPLICABLE.value] = True
    if row.metric_id:
        entry[MetricEntryKey.METRIC_ID.value] = str(row.metric_id)
    if row.has_override and row.override:
        entry[OVERRIDE_KEY] = row.override
    if units:
        entry[MetricEntryKey.SPANS.value] = [_unit_entry(unit) for unit in units]
    return entry


def entries_of(rows: Iterable[Any]) -> Dict[str, Dict[str, Any]]:
    """One subject's rows as the ``metrics`` dict the API returns: each combined row with its
    units as ``spans``, keyed by metric name. Two metrics sharing a name on one subject are
    told apart by a number after the second's name."""
    units: Dict[Any, List[Any]] = {}
    combined = []
    for row in rows:
        if row.level == MetricResultLevel.UNIT.value:
            units.setdefault((row.metric_id, row.metric_name), []).append(row)
        else:
            combined.append(row)
    entries: Dict[str, Dict[str, Any]] = {}
    for row in combined:
        key, n = row.metric_name, 1
        while key in entries:
            n += 1
            key = f"{row.metric_name} ({n})"
        own = sorted(
            units.get((row.metric_id, row.metric_name), []), key=lambda u: u.unit_index or 0
        )
        entries[key] = _entry(row, own)
    return entries


def entries_by_test_result(db: Session, ids: Iterable[Any]) -> Dict[Any, Dict[str, Any]]:
    """Each test result's stored results as the ``metrics`` dict, in one query."""
    rows = results_for_test_results(db, list(ids))
    return {result_id: entries_of(own) for result_id, own in rows.items()}


def subject_entries(db: Session, key: SubjectKey) -> Dict[str, Dict[str, Any]]:
    """One subject's stored results as the ``metrics`` dict."""
    return entries_of(metric_rows(db, *key.criteria()))


def save_override(db: Session, key: SubjectKey, metric_name: str, entry: Mapping[str, Any]) -> None:
    """Store a reviewer's change to one entry (from ``subject_entries``) on its combined row:
    the verdict, the override record, and an error the override set aside. The entry's metric
    id finds the row, since a second metric of the same name is listed as "name (2)"."""
    metric_id = entry.get(MetricEntryKey.METRIC_ID)
    for row in metric_rows(db, *key.criteria()):
        same = str(row.metric_id) == metric_id if metric_id else row.metric_name == metric_name
        if row.level != MetricResultLevel.METRIC.value or not same:
            continue
        automated, has_override = override_state(entry)
        set_metric_override(
            db,
            row.id,
            {
                "is_successful": effective_verdict(entry),
                "automated_success": automated,
                "has_override": has_override,
                "override": _json(entry.get(OVERRIDE_KEY)) if has_override else None,
                "details": _details(entry, _ENTRY_COLUMNS),
            },
        )
        if row.has_override and not has_override:
            _settle_after_dropping_copies(db, drop_carried_overrides(db, [row.id]))
        return


def _settle_after_dropping_copies(db: Session, test_result_ids: List[UUID]) -> None:
    """Each re-score result whose carried override went takes its verdict from its rows again."""
    from rhesis.backend.app.crud.test_result import get_test_results_by_ids
    from rhesis.backend.app.services.annotation_override.test_result import (
        recalculate_overall_status,
    )

    for result in get_test_results_by_ids(db, test_result_ids):
        recalculate_overall_status(result)


def metric_ids_of(configs: Iterable[Any]) -> Dict[str, Any]:
    """Names to ids of the metric configs that ran, for those that carry an id."""
    return {config.name: config.id for config in configs if getattr(config, "id", None)}


def test_result_subject(
    db: Session, test_result_id: UUID, organization_id: Any, test_run_id: Any
) -> Optional[Subject]:
    """The subject of a test result a run just inserted. Its project is the one the session
    stamped on the row (none outside a project), so nothing reads the row back."""
    from rhesis.backend.app.database import _SCOPE_KEY
    from rhesis.backend.app.scope import current_scope

    if not organization_id:
        return None
    scope = db.info.get(_SCOPE_KEY) or current_scope()
    return Subject(
        key=SubjectKey.for_test_result(test_result_id),
        organization_id=organization_id,
        project_id=getattr(scope, "project_id", None) or None,
        # Just written: now, without reading its server-set created_at back.
        occurred_at=datetime.now(timezone.utc),
        test_run_id=test_run_id,
    )


def store_test_result_rows(
    db: Session,
    subject: Optional[Subject],
    metrics: Mapping[str, Any],
    trace_id: Optional[str] = None,
    *,
    fresh: bool = False,
) -> int:
    """Rows for a test result, once its traces are linked so the rows can name its trace.
    A re-score's result names the trace it judged, as the trace stays linked to the run
    that produced it. A ``fresh`` result was just inserted: ``trace_id`` is all it has, and
    it has no rows to replace."""
    if subject is None or not metrics:
        return 0
    if not fresh:
        trace_id = trace_id or first_trace_id_of_test_result(db, subject.key.test_result_id)
    return store_metric_results(db, replace(subject, trace_id=trace_id), metrics, fresh=fresh)


def sync_posted_test_result_rows(db: Session, result: Any, test_metrics: Any) -> int:
    """Rows for a test result posted or updated through the API, with the ``test_metrics``
    it was sent: every earlier row of the result goes, metrics removed included. Nothing
    evaluated these results, so their metric ids are looked up by name."""
    subject = Subject(
        key=SubjectKey.for_test_result(result.id),
        organization_id=result.organization_id,
        project_id=result.project_id,
        occurred_at=result.created_at or datetime.now(timezone.utc),
        test_run_id=result.test_run_id,
        trace_id=first_trace_id_of_test_result(db, result.id),
    )
    metrics = (test_metrics or {}).get(METRICS_KEY) if isinstance(test_metrics, dict) else None
    return store_metric_results(
        db, subject, metrics if isinstance(metrics, dict) else {}, by_name=True, replace_all=True
    )


def store_trace_rows(
    db: Session,
    anchor: Any,
    subject_span_id: Optional[str],
    metrics: Mapping[str, Any],
    configs: Iterable[Any],
    test_run_id: Optional[UUID] = None,
) -> int:
    """Rows for one production evaluation, replacing every row of its subject. ``anchor`` is
    the root span row the results hang off: the turn's root, or for conversation-phase
    results (``subject_span_id`` None) the first root of the trace. ``test_run_id`` is a
    re-score's run, which writes rows of its own beside live scoring's and carries their
    reviewers' overrides."""
    if test_run_id is not None:
        carry_overrides(
            metrics,
            overrides_on_subject(db, anchor.project_id, anchor.trace_id, subject_span_id),
        )
    subject = Subject(
        key=SubjectKey.for_trace(anchor.project_id, anchor.trace_id, subject_span_id, test_run_id),
        organization_id=anchor.organization_id,
        project_id=anchor.project_id,
        occurred_at=anchor.start_time,
        test_run_id=test_run_id,
        trace_id=anchor.trace_id,
        span_row_id=anchor.id,
        environment=anchor.environment,
    )
    return store_metric_results(db, subject, metrics, metric_ids_of(configs), replace_all=True)


def carry_overrides(metrics: Mapping[str, Any], earlier: Iterable[Any]) -> None:
    """Put each reviewer's override from ``earlier`` combined rows on the same metric's entry
    in a re-score's ``metrics``, marked as carried from that row. The entry's own verdict
    becomes the override's original value, so a reader can tell when it disagrees."""
    earlier = list(earlier)
    by_id = {str(row.metric_id): row for row in earlier if row.metric_id}
    by_name = {row.metric_name: row for row in earlier}
    for key, entry in stored_entries(metrics).items():
        if entry.get(MetricEntryKey.NOT_APPLICABLE):
            continue
        metric_id = entry.get(MetricEntryKey.METRIC_ID)
        row = by_id.get(str(metric_id)) if metric_id else by_name.get(row_name(key, entry))
        if row is None or not row.override:
            continue
        override = {
            k: v for k, v in row.override.items() if k not in (ORIGINAL_ERROR_KEY, CARRIED_FROM_KEY)
        }
        override[ORIGINAL_VALUE_KEY] = _verdict(entry.get(MetricEntryKey.IS_SUCCESSFUL))
        override[CARRIED_FROM_KEY] = str(row.id)
        error = entry.pop(MetricEntryKey.ERROR.value, None)
        if error is not None:
            override[ORIGINAL_ERROR_KEY] = error
        entry[OVERRIDE_KEY] = override
        entry[MetricEntryKey.IS_SUCCESSFUL.value] = row.is_successful


def _nodes(roots: Iterable[Any]) -> Iterator[Any]:
    for node in roots:
        yield node
        yield from _nodes(node.children)


def _judged_span(row: Any) -> Optional[str]:
    """The span a stored row judged, or None for a row about the whole trace.

    A unit row judged its span. A production turn's row judged the turn's root when its
    metric judged the turn; one combining a per-span metric's units, a conversation's, and a
    test result's own judged no single span, so they don't colour one (#3022)."""
    if row.level == MetricResultLevel.UNIT.value:
        return row.unit_span_id
    if row.subject_span_id and row.target == TURN_TARGET:
        return row.subject_span_id
    return None


@dataclass
class TraceResults:
    """A trace's stored rows for the trace view: by span, and those about the whole trace."""

    span_verdicts: Dict[str, ResultVerdict]
    trace_results: List[MetricResultRead]
    span_citations: Dict[str, List[SpanCitation]] = field(default_factory=dict)


def _citing_metric(metric_id: Any, metric_name: str) -> Tuple[str, str]:
    """Which metric a citation is from: its id, else its name for a row without one."""
    return (str(metric_id), "") if metric_id else ("", metric_name)


def _cite(citations: Dict[str, List[SpanCitation]], result: MetricResultRead) -> None:
    """Add ``result`` under each span its judge cited, once per metric and source. Two
    metrics sharing a name stay apart by id. A cited span without an id (a reported tool
    call) can't be marked in the tree."""
    metric = _citing_metric(result.metric_id, result.metric_name)
    for span in result.relevant_spans or []:
        if not span.span_id:
            continue
        cited = citations.setdefault(span.span_id, [])
        if not any(
            _citing_metric(c.metric_id, c.metric_name) == metric and c.source == result.source
            for c in cited
        ):
            cited.append(
                SpanCitation(
                    metric_name=result.metric_name,
                    metric_id=result.metric_id,
                    source=result.source,
                    verdict=result.verdict,
                )
            )


def attach_trace_results(
    db: Session, project_id: Any, trace_id: str, roots: List[Any]
) -> TraceResults:
    """Put each stored row that judged a span on that span node's ``metric_results``, with
    the worst verdict per such span; rows about the whole trace go to ``trace_results``. The
    spans judges cited are read from the same rows, into ``span_citations``."""
    by_span_id = {node.span_id: node for node in _nodes(roots)}
    found = TraceResults(span_verdicts={}, trace_results=[])
    for row in results_for_trace(db, project_id, trace_id):
        result = MetricResultRead.model_validate(row)
        _cite(found.span_citations, result)
        node = by_span_id.get(_judged_span(row))
        if node is None:
            found.trace_results.append(result)
            continue
        node.metric_results.append(result)
        worst = found.span_verdicts.get(node.span_id)
        if worst is None or RESULT_VERDICT_RANK[result.verdict] > RESULT_VERDICT_RANK[worst]:
            found.span_verdicts[node.span_id] = result.verdict
    return found


def attach_test_result_rows(db: Session, results: List[Any]) -> List[Any]:
    """Give each test result its trace id, its stored rows and, built from them, its
    ``test_metrics``, for test result responses: one query each for the page."""
    ids = [result.id for result in results if getattr(result, "id", None)]
    rows = results_for_test_results(db, ids)
    trace_ids = trace_ids_of_test_results(db, ids)
    for result in results:
        own = rows.get(result.id, [])
        result.metric_results = [MetricResultRead.model_validate(row) for row in own]
        result.test_metrics = {METRICS_KEY: entries_of(own)}
        result.trace_id = trace_ids.get(result.id)
    return results


def link_test_result_rows(db: Session, test_result_id: Any) -> int:
    """Once a test result's spans are linked to it, give its rows the trace they lacked and
    hang its units off their spans. Only rows still missing them change, within the result's
    org and project. Returns the rows changed."""
    test_result_id = UUID(str(test_result_id))
    scope = scope_of_test_result(db, test_result_id)
    trace_id = first_trace_id_of_test_result(db, test_result_id) if scope else None
    if not trace_id:
        return 0
    organization_id, project_id = scope
    filled = fill_test_result_trace(db, test_result_id, organization_id, project_id, trace_id)
    units = unresolved_units(db, test_result_id, trace_id)
    resolved = span_row_ids(
        db, organization_id, project_id, trace_id, [span_id for _, span_id in units]
    )
    hung = set_span_rows(
        db, {row_id: resolved[span_id] for row_id, span_id in units if span_id in resolved}
    )
    return len(filled) + hung
