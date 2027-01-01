"""Turn a stored ``metrics`` dict into ``metric_result`` rows, and keep them in step.

One ``metric`` row per entry (its combined verdict) and one ``unit`` row per entry in its
``spans``. The JSONB stays the record the drawer and API read; these rows are what insights
and the trace view query.

Values a row can't hold (a turn out of range, an over-long trace id, a verdict that isn't a
bool, text with a NUL byte) are normalised, so one odd unit never costs a subject its rows.
On the job paths a write that still fails is logged with ``WRITE_FAILED_MARKER`` and counted,
and the result itself stands; the API path raises instead.
"""

import json
import logging
import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple
from uuid import UUID

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import (
    METRIC_RESULT_REASON_LIMIT,
    RESULT_VERDICT_RANK,
    MetricEntryKey,
    MetricResultLevel,
    MetricResultSource,
    ResultVerdict,
)
from rhesis.backend.app.crud.metric_result import (
    MetricMatch,
    SubjectKey,
    fill_test_result_trace,
    metric_ids_by_name,
    metric_names_by_id,
    replace_metric_rows,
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
ORIGINAL_NOT_APPLICABLE_KEY = "original_not_applicable"
#: Key of the metrics dict inside ``test_result.test_metrics``.
METRICS_KEY = "metrics"
#: Longest span id a row stores (OpenTelemetry span ids are 16 hex characters).
_SPAN_ID_LENGTH = 16
#: Longest trace id a row stores (OpenTelemetry trace ids are 32 hex characters).
_TRACE_ID_LENGTH = 32
#: The largest unit index the column holds.
_MAX_UNIT_INDEX = 32767

#: Log marker for a job-path row write that failed. Stable and greppable: alert on its rate.
WRITE_FAILED_MARKER = "metric_result.write_failed"
#: Failed job-path writes in this process, for tests and a health view.
write_failures = 0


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


def _reason(value: Any) -> Optional[str]:
    return _text(value)[:METRIC_RESULT_REASON_LIMIT] if value else None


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
    A metric that errored, or had nothing to judge, has no automated verdict."""
    override = entry.get(OVERRIDE_KEY)
    has_override = isinstance(override, dict) and bool(override)
    if entry_error(entry) or (has_override and override.get(ORIGINAL_NOT_APPLICABLE_KEY)):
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


def _verdict_values(entry: Mapping[str, Any]) -> Dict[str, Any]:
    score, label = _score(entry.get(MetricEntryKey.SCORE))
    return {
        "is_successful": _verdict(entry.get(MetricEntryKey.IS_SUCCESSFUL)),
        "not_applicable": entry.get(MetricEntryKey.NOT_APPLICABLE) is True,
        "score": score,
        "score_label": label,
        "reason": _reason(entry.get(MetricEntryKey.REASON)),
        "measured": _json(entry.get(MetricEntryKey.MEASURED)),
        "expected": _json(entry.get(MetricEntryKey.EXPECTED)),
        "relevant_spans": _relevant_spans(entry.get(MetricEntryKey.RELEVANT_SPANS)),
    }


def _base(subject: Subject, name: str, metric_id: Optional[UUID]) -> Dict[str, Any]:
    return {
        "organization_id": subject.organization_id,
        "project_id": subject.project_id,
        "source": subject.key.source.value,
        "metric_id": metric_id,
        "metric_name": _text(name),
        "test_result_id": subject.key.test_result_id,
        "test_run_id": subject.test_run_id,
        "subject_span_id": subject.key.subject_span_id,
        "environment": subject.environment,
        "occurred_at": subject.occurred_at,
    }


def _target(entry: Mapping[str, Any]) -> str:
    # A result posted or stored without a target judged the turn.
    return _text(entry.get(MetricEntryKey.TARGET)) or TURN_TARGET


def _metric_row(subject: Subject, name: str, entry: Mapping[str, Any], metric_id) -> Dict:
    automated, has_override = override_state(entry)
    values = _verdict_values(entry)
    errored = bool(entry_error(entry))
    if errored:
        # The stored 0.0 is a placeholder; counted, it would pull averages down.
        values.update(score=None, score_label=None)
    return {
        **_base(subject, name, metric_id),
        **values,
        "is_successful": effective_verdict(entry),
        "errored": errored,
        "level": MetricResultLevel.METRIC.value,
        "target": _target(entry),
        "trace_id": subject.trace_id,
        "span_row_id": subject.span_row_id,
        "unit_span_id": None,
        "unit_index": None,
        "span_kind": None,
        "span_name": None,
        "agent_name": None,
        "automated_success": automated,
        "has_override": has_override,
    }


def _unit_trace_id(subject: Subject, unit: Mapping[str, Any]) -> Optional[str]:
    # The subject's own trace wins: production units are keyed by it, and a test result's is
    # the stored one. A unit's own id only helps a result whose trace isn't linked yet.
    if subject.trace_id or subject.key.source is MetricResultSource.TRACE:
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
                "errored": False,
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
                "automated_success": None,
                "has_override": False,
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
    for name, entry in stored_entries(metrics).items():
        stamped = entry.get(MetricEntryKey.METRIC_ID) if trust_stamped else None
        metric_id = stamped or metric_ids.get(name)
        rows.append(_metric_row(subject, name, entry, metric_id))
        rows.extend(_unit_rows(subject, name, entry, metric_id, span_rows))
    return rows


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
    checked = {
        name: entry.get(MetricEntryKey.METRIC_ID)
        for name, entry in entries.items()
        if names.get(str(entry.get(MetricEntryKey.METRIC_ID))) == name
    }
    unchecked = [name for name in entries if name not in checked]
    return {**(metric_ids_by_name(db, unchecked) if unchecked else {}), **checked}


def store_metric_results(
    db: Session,
    subject: Subject,
    metrics: Optional[Mapping[str, Any]],
    metric_ids: Optional[Mapping[str, UUID]] = None,
    *,
    by_name: bool = False,
    replace_all: bool = False,
    strict: bool = False,
) -> int:
    """Replace the rows of every metric in ``metrics`` on ``subject``, in the caller's
    transaction. A row's metric id is the one the evaluator stamped on its entry, else the
    one ``metric_ids`` gives for its name; ``by_name`` looks up the rest by name, for results
    that never passed through the evaluator. ``replace_all`` drops the subject's rows of
    metrics no longer in ``metrics`` too.

    Returns the rows written. ``strict`` (the API path) lets a failed write raise; otherwise
    it is logged and counted, returns 0, and the caller's own writes stand."""
    metrics = metrics or {}
    if not metrics and not replace_all:
        return 0
    if strict:
        return _write(db, subject, metrics, metric_ids, by_name, replace_all)
    try:
        with db.begin_nested():
            return _write(db, subject, metrics, metric_ids, by_name, replace_all)
    except Exception:
        _record_failure(subject, metrics)
        return 0


def _write(db, subject, metrics, metric_ids, by_name, replace_all) -> int:
    metric_ids = dict(metric_ids or {})
    if by_name:
        metric_ids = {**_ids_by_name(db, metrics), **metric_ids}
    span_rows = _resolve_span_rows(db, subject, metrics)
    rows = build_rows(subject, metrics, metric_ids, span_rows, trust_stamped=not by_name)
    names = None if replace_all else metrics.keys()
    return replace_results(db, subject.key, names, rows)


def _record_failure(subject: Subject, metrics: Mapping[str, Any]) -> None:
    global write_failures
    write_failures += 1
    key = subject.key
    logger.exception(
        f"{WRITE_FAILED_MARKER}: storing metric result rows failed for org "
        f"{subject.organization_id}, project {subject.project_id}, test result "
        f"{key.test_result_id}, trace {key.trace_id}, subject span {key.subject_span_id}, "
        f"metrics {sorted(metrics)}",
        extra={
            "marker": WRITE_FAILED_MARKER,
            "organization_id": str(subject.organization_id),
            "project_id": str(subject.project_id),
            "test_result_id": str(key.test_result_id),
            "trace_id": key.trace_id,
            "subject_span_id": key.subject_span_id,
            "metric_names": sorted(metrics),
        },
    )


def owning_session(obj: Any) -> Optional[Session]:
    """The session ``obj`` is loaded in, or None for a detached or unmapped object."""
    state = sa_inspect(obj, raiseerr=False)
    return state.session if state is not None else None


def mirror_override(
    db: Session, key: SubjectKey, metric_name: str, entry: Mapping[str, Any]
) -> None:
    """Copy a reviewer's override of one stored entry onto its combined row."""
    automated, has_override = override_state(entry)
    set_metric_override(
        db,
        key,
        metric_name,
        effective_verdict(entry),
        automated,
        has_override,
        entry.get(MetricEntryKey.NOT_APPLICABLE) is True,
    )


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
    db: Session, subject: Optional[Subject], metrics: Mapping[str, Any]
) -> int:
    """Rows for a test result, once its traces are linked so the rows can name its trace."""
    if subject is None or not metrics:
        return 0
    trace_id = first_trace_id_of_test_result(db, subject.key.test_result_id)
    return store_metric_results(db, replace(subject, trace_id=trace_id), metrics)


def sync_posted_test_result_rows(db: Session, result: Any) -> int:
    """Rows for a test result posted or updated through the API, with its ``test_metrics``
    as they now stand: every earlier row of the result goes, metrics removed included.
    Nothing evaluated these results, so their metric ids are looked up by name."""
    subject = Subject(
        key=SubjectKey.for_test_result(result.id),
        organization_id=result.organization_id,
        project_id=result.project_id,
        occurred_at=result.created_at or datetime.now(timezone.utc),
        test_run_id=result.test_run_id,
        trace_id=first_trace_id_of_test_result(db, result.id),
    )
    metrics = (result.test_metrics or {}).get(METRICS_KEY)
    return store_metric_results(
        db,
        subject,
        metrics if isinstance(metrics, dict) else {},
        by_name=True,
        replace_all=True,
        strict=True,
    )


def store_trace_rows(
    db: Session,
    anchor: Any,
    subject_span_id: Optional[str],
    metrics: Mapping[str, Any],
    configs: Iterable[Any],
    replaced: Optional[MetricMatch] = None,
) -> int:
    """Rows for one production evaluation. ``anchor`` is the root span row the results hang
    off: the turn's root, or for conversation-phase results (``subject_span_id`` None) the
    first root of the trace. ``replaced`` (a re-score of some metrics) replaces only those
    metrics' rows; otherwise every row of the subject is replaced."""
    subject = Subject(
        key=SubjectKey.for_trace(anchor.project_id, anchor.trace_id, subject_span_id),
        organization_id=anchor.organization_id,
        project_id=anchor.project_id,
        occurred_at=anchor.start_time,
        trace_id=anchor.trace_id,
        span_row_id=anchor.id,
        environment=anchor.environment,
    )
    if replaced is not None:
        return _store_rows_of(db, subject, metrics, metric_ids_of(configs), replaced)
    # A phase's evaluation overwrites the span's JSONB for it, so it replaces all its rows.
    return store_metric_results(db, subject, metrics, metric_ids_of(configs), replace_all=True)


def _store_rows_of(
    db: Session,
    subject: Subject,
    metrics: Mapping[str, Any],
    metric_ids: Mapping[str, Any],
    replaced: MetricMatch,
) -> int:
    """Replace only the ``replaced`` metrics' rows of ``subject``; a failed write is logged
    and counted, as for ``store_metric_results``."""
    try:
        with db.begin_nested():
            span_rows = _resolve_span_rows(db, subject, metrics)
            rows = build_rows(subject, metrics, dict(metric_ids), span_rows, trust_stamped=True)
            return replace_metric_rows(db, subject.key, replaced, rows)
    except Exception:
        _record_failure(subject, metrics)
        return 0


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


def attach_test_result_rows(db: Session, results: List[Any], with_rows: bool = True) -> List[Any]:
    """Give each test result its trace id, and with ``with_rows`` its stored rows, for test
    result responses: one query each for the whole page."""
    ids = [result.id for result in results if getattr(result, "id", None)]
    rows = results_for_test_results(db, ids) if with_rows else {}
    trace_ids = trace_ids_of_test_results(db, ids)
    for result in results:
        result.metric_results = [
            MetricResultRead.model_validate(row) for row in rows.get(result.id, [])
        ]
        result.trace_id = trace_ids.get(result.id)
    return results


#: How far back the periodic reconcile looks; it runs hourly, so this covers missed runs.
RECONCILE_WINDOW = timedelta(hours=6)


def reconcile_metric_results(connection: Any, window: timedelta = RECONCILE_WINDOW) -> int:
    """Write rows for recent results whose job-path row write failed. Commits after each
    tenant scope. Returns the rows written."""
    from rhesis.backend.alembic.utils.metric_result_backfill import backfill

    since = datetime.now(timezone.utc) - window
    return backfill(connection, since=since, after_scope=connection.commit)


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
