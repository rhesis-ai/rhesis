"""CRUD operations for OpenTelemetry traces and spans.

Import the functions directly::

    from rhesis.backend.app.crud.telemetry import query_traces
"""

import logging
import re
import uuid
import zlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import (
    Any,
    Callable,
    Collection,
    Dict,
    Iterable,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Set,
    Tuple,
    Union,
)
from uuid import UUID

from sqlalchemy import (
    Integer,
    String,
    Text,
    and_,
    any_,
    asc,
    case,
    cast,
    column,
    desc,
    distinct,
    false,
    func,
    insert,
    literal,
    literal_column,
    or_,
    select,
    text,
    true,
    union,
)
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy.orm import Session, aliased, make_transient_to_detached, undefer

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    ENDPOINT_ID_SPAN_ATTRIBUTE,
    PLATFORM_TURN_ATTRIBUTES,
    REPORTED_SPAN_SOURCE,
    AISpanAttributes,
    EnrichedDataKeys,
    EntityType,
    TestExecutionContext,
    TraceMetricsSection,
)
from rhesis.backend.app.crud.metric_result import move_trace_rows
from rhesis.backend.app.crud.span_sql import (
    SKIP_AGENT,
    SKIP_MODEL,
    SKIP_SPAN_NAME,
    SKIP_SPAN_TYPE,
    indexed_attribute_text,
    provider_clause,
    run_trace_clause,
    span_agent_expr,
    span_breakdown_entry,
    span_cost_expr,
    span_filter_clauses,
    span_is_root_expr,
    span_model_expr,
    span_name_field_sql,
    span_recorded_provider_expr,
    span_scope,
    span_sort_clauses,
    span_token_columns,
)
from rhesis.backend.app.crud.trace_usage import (
    refresh_trace_usage_isolated,
    store_trace_enrichment,
)
from rhesis.backend.app.crud.usage_sql import (
    distinct_breakdown_pairs,
    enriched_cost_expr,
    enriched_token_expr,
    provider_breakdown_clause,
    span_total_tokens_expr,
    trace_first_model_expr,
)
from rhesis.backend.app.schemas.telemetry import (
    OTELSpanCreate,
    SpanFilters,
    StatusCode,
    TraceSource,
    TraceType,
)
from rhesis.backend.app.services.telemetry.providers import (
    normalize_provider,
    resolve_provider,
)
from rhesis.backend.app.services.telemetry.span_types import classify_span_type
from rhesis.backend.app.utils.crud_utils import bulk_update, clean_strings_recursive
from rhesis.backend.app.utils.query_utils import QueryBuilder, include, resolve_chain
from rhesis.backend.app.utils.sql_like import escape_like_pattern
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.constants import ConversationContext

logger = logging.getLogger(__name__)


def validate_uuid_param(value: Optional[str], param_name: str) -> Optional[UUID]:
    """Validate and convert a UUID string, raising a 400 rather than a 500 on garbage."""
    from fastapi import HTTPException

    if not value:
        return None
    try:
        return UUID(value)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400, detail=f"Invalid UUID format for {param_name}: {value}"
        )


# Grid fields the traces list can sort by, mapped to how each is ordered in SQL.
#
# Deliberately a whitelist: the columns left out (conversation_input, endpoint_name,
# trace_metrics_status) have no SQL sort key -- they come from a JSONB attribute, a
# three-hop join and a relationship -- so the grid marks them unsortable rather than
# sorting one page of rows and calling it ordered.
TRACE_SORT_FIELDS = frozenset(
    {
        "start_time",
        "duration_ms",
        "trace_id",
        "environment",
        "root_operation",
        "span_count",
        "total_tokens",
        "total_input_tokens",
        "total_output_tokens",
        "total_cost_usd",
        "total_input_cost_usd",
        "total_output_cost_usd",
        "model",
    }
)


def _trace_sort_clauses(
    sort_by: Optional[str], sort_order: str, span_count_col, llm_tokens_col
) -> list:
    """ORDER BY clauses for the traces list.

    Sorting is server-side so a page of results is genuinely the top N of the whole
    filtered set, not the newest N reshuffled in the browser.

    Always ends with start_time then id. Without a tiebreaker the many rows tied at
    zero cost have no defined order between pages, and pagination silently repeats
    and skips rows.
    """
    from fastapi import HTTPException

    if sort_by and sort_by not in TRACE_SORT_FIELDS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Cannot sort traces by '{sort_by}'. "
                f"Sortable fields: {', '.join(sorted(TRACE_SORT_FIELDS))}"
            ),
        )

    columns = {
        "start_time": models.Trace.start_time,
        "duration_ms": models.Trace.duration_ms,
        "trace_id": models.Trace.trace_id,
        "environment": models.Trace.environment,
        "root_operation": models.Trace.span_name,
        "span_count": span_count_col,
        # Every figure below goes through the same expression the response is built
        # from, so ordering and the number on screen cannot disagree. That matters more
        # than it sounds: no trace in the database carries the trace-level input/output
        # cost keys yet, so reading them directly would sort every row as NULL and leave
        # the new columns tied.
        #
        # Tokens keep their pre-enrichment fallback -- the enriched total, else the
        # breakdown, else the llm.invoke sum -- mirroring trace_usage_totals.
        "total_tokens": func.coalesce(
            enriched_token_expr(
                models.Trace.enriched_data,
                EnrichedDataKeys.TOTAL_TOKENS,
                EnrichedDataKeys.TOTAL_TOKENS,
            ),
            llm_tokens_col,
            0,
        ),
        # The split has no span-level fallback, in SQL or in Python: a list row is one
        # span, and only enrichment knows how a trace divided.
        "total_input_tokens": enriched_token_expr(
            models.Trace.enriched_data,
            EnrichedDataKeys.TOTAL_INPUT_TOKENS,
            EnrichedDataKeys.INPUT_TOKENS,
        ),
        "total_output_tokens": enriched_token_expr(
            models.Trace.enriched_data,
            EnrichedDataKeys.TOTAL_OUTPUT_TOKENS,
            EnrichedDataKeys.OUTPUT_TOKENS,
        ),
        # Cost has no pre-enrichment fallback at all, so an unpriced trace stays NULL
        # and sinks under nullslast rather than leading a "most expensive first" list.
        # That also matches what the row shows for it: a dash, not a zero.
        "total_cost_usd": enriched_cost_expr(
            models.Trace.enriched_data,
            EnrichedDataKeys.TOTAL_COST_USD,
            EnrichedDataKeys.TOTAL_COST_USD,
            default=None,
        ),
        "total_input_cost_usd": enriched_cost_expr(
            models.Trace.enriched_data,
            EnrichedDataKeys.TOTAL_INPUT_COST_USD,
            EnrichedDataKeys.INPUT_COST_USD,
            default=None,
        ),
        "total_output_cost_usd": enriched_cost_expr(
            models.Trace.enriched_data,
            EnrichedDataKeys.TOTAL_OUTPUT_COST_USD,
            EnrichedDataKeys.OUTPUT_COST_USD,
            default=None,
        ),
        # Alphabetically first, matching the model the cell shows before its "+N".
        "model": trace_first_model_expr(models.Trace.enriched_data),
    }

    descending = sort_order.lower() != "asc"
    clauses = []

    if sort_by:
        expression = columns[sort_by]
        ordered = desc(expression) if descending else asc(expression)
        clauses.append(ordered.nullslast())

    if sort_by != "start_time":
        clauses.append(desc(models.Trace.start_time))
    clauses.append(desc(models.Trace.id))

    return clauses


class TraceRow(NamedTuple):
    """A single row returned by query_traces.

    Using a NamedTuple instead of a plain tuple so callers can access fields
    by name (row.trace, row.span_count, row.total) instead of by index.
    """

    trace: models.Trace
    span_count: int
    total: int
    tags_count: int
    comments_count: int
    # Summed over the trace's llm.invoke spans. Only used when the trace has not
    # been enriched yet -- see services/telemetry/token_totals.py.
    llm_tokens: int
    # The trace's first root span, which carries its verdict and annotations. The
    # listed row is the latest turn's root (or, listing every span, any span), so the
    # two can differ. None for a trace with no root span, which has no verdict.
    first_root: Optional[models.Trace]


def _first_root_per_trace(db: Session, root_filters: list):
    """One row per trace_id: its first root span, by start_time then id.

    The canonical row of a conversation: the evaluator derives its verdict from
    it, and annotations on the trace as a whole are filed against it.
    """
    return (
        db.query(models.Trace.id, models.Trace.trace_id, models.Trace.trace_metrics_status_id)
        .filter(*root_filters)
        .distinct(models.Trace.trace_id)
        .order_by(models.Trace.trace_id, asc(models.Trace.start_time), asc(models.Trace.id))
        .subquery()
    )


def first_root_of(spans: List[models.Trace]) -> Optional[models.Trace]:
    """The first root among a trace's loaded *spans*, picked as the queries here pick it
    (start_time, then id). None when none is a root: like the list, a trace with no root
    span has no verdict or annotations."""
    roots = [span for span in spans if span.parent_span_id is None]
    return min(roots, key=lambda span: (span.start_time, span.id), default=None)


def get_first_root_id(
    db: Session, trace_id: str, column: Any = models.Trace.id, by: Any = models.Trace.trace_id
) -> Optional[Any]:
    """*column* (the row id by default) of the first root span of the trace with this OTEL
    id, if ingested. *by* ``source_trace_id`` finds the root that arrived with the id."""
    row = (
        db.query(column)
        .filter(by == trace_id, models.Trace.parent_span_id.is_(None))
        .order_by(asc(models.Trace.start_time), asc(models.Trace.id))
        .first()
    )
    return row[0] if row else None


def current_trace_ids(db: Session, trace_ids: List[str]) -> Dict[str, str]:
    """The trace to open for each of *trace_ids*: the conversation's, for a turn that moved
    onto it, else the id itself."""
    trace = models.Trace
    roots = db.query(trace.trace_id).filter(
        trace.trace_id.in_(trace_ids), trace.parent_span_id.is_(None)
    )
    # A trace with a root of its own didn't move, whatever another span gives as its source.
    others = set(trace_ids) - {trace_id for (trace_id,) in roots.distinct()}
    current = {trace_id: trace_id for trace_id in trace_ids}
    if others:
        # A turn's spans move together, so any of them tells.
        moved = db.query(trace.source_trace_id, trace.trace_id).filter(
            trace.source_trace_id.in_(others)
        )
        current.update(moved.distinct().all())
    return current


def current_trace_id(db: Session, trace_id: str) -> str:
    """``current_trace_ids`` for a single id."""
    return current_trace_ids(db, [trace_id])[trace_id]


def effect_totals(
    db: Session, test_run_id: Any, without_tests: Collection[str] = ()
) -> List[Tuple[str, int, int]]:
    """Per probe of a run: tests with at least one change, and changes in all."""
    probe = models.Trace.attributes[AIAttributes.EFFECT_PROBE].astext
    changes = cast(models.Trace.attributes[AIAttributes.EFFECT_CHANGES].astext, Integer)
    rows = (
        db.query(
            probe,
            func.count().filter(changes > 0),
            func.coalesce(func.sum(changes), 0),
        )
        .filter(
            models.Trace.test_run_id == test_run_id,
            models.Trace.span_type == AIAttributes.OPERATION_EFFECT,
            models.Trace.test_id.not_in(without_tests),
        )
        .group_by(probe)
        .order_by(probe)
        .all()
    )
    return [(name, int(tests), int(total)) for name, tests, total in rows]


# ============================================================================
# Trace CRUD Operations (OpenTelemetry Traces)
# ============================================================================


# Ingest locks hash keys into this many buckets per organization, so a batch
# spanning thousands of traces takes a bounded number of locks. Advisory locks
# share Postgres's lock table with every other session.
INGEST_LOCK_BUCKETS = 256


def lock_ingest_buckets(db: Session, namespace: str, keys: Iterable[str]) -> None:
    """Hold, until the transaction ends, the advisory locks of ``keys``' buckets.

    Taken in sorted order, so jobs locking overlapping buckets cannot deadlock.
    """
    buckets = sorted({zlib.crc32(key.encode()) % INGEST_LOCK_BUCKETS for key in keys})
    if not buckets:
        return
    # One statement for all of them: Postgres evaluates the select list left to right,
    # so the sorted order still holds.
    db.execute(
        select(
            *[
                func.pg_advisory_xact_lock(func.hashtextextended(f"{namespace}:{bucket}", 0))
                for bucket in buckets
            ]
        )
    )


def lock_traces_for_ingest(db: Session, organization_id: str, trace_ids: Iterable[str]) -> None:
    """Serialize ingest per trace until the transaction ends.

    Ingest workers run in parallel and exporters retry, so two copies of a span
    can be stored at once; each would pass the duplicate check before the other
    commits. Locking the trace closes that window.
    """
    lock_ingest_buckets(db, f"trace-ingest:{organization_id}", trace_ids)


def advisory_xact_lock(db: Session, key: str) -> None:
    """Block until this transaction holds the advisory lock named ``key``."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


def first_root_start_time(db: Session, trace_id: str) -> Optional[datetime]:
    """When the earliest stored root span of a trace started, if it has one."""
    return (
        db.query(func.min(models.Trace.start_time))
        .filter(models.Trace.trace_id == trace_id, models.Trace.parent_span_id.is_(None))
        .scalar()
    )


def load_trace_spans(
    db: Session, trace_ids: Iterable[str], project_id: Optional[str] = None
) -> List[models.Trace]:
    """Every stored span of *trace_ids* in the bound project (or *project_id*), oldest first."""
    trace_ids = list(set(trace_ids))
    if not trace_ids:
        return []
    query = db.query(models.Trace).filter(models.Trace.trace_id.in_(trace_ids))
    if project_id is not None:
        query = query.filter(models.Trace.project_id == project_id)
    return query.order_by(models.Trace.start_time.asc()).all()


#: How far back the target preview looks for traces, so it never groups a project's every root.
RECENT_TRACE_DAYS = 30


def recent_trace_ids(db: Session, project_id: str, limit: int) -> List[str]:
    """The ids of the project's ``limit`` latest traces of the last ``RECENT_TRACE_DAYS``,
    newest first, by their latest root span.

    Roots as the span tree has them (a span whose parent isn't stored), so a trace whose
    roots are orphans counts; a trace with no root at all is left out.
    """
    trace = models.Trace
    since = datetime.now(timezone.utc) - timedelta(days=RECENT_TRACE_DAYS)
    latest = func.max(trace.start_time)
    rows = (
        db.query(trace.trace_id)
        .filter(
            trace.project_id == project_id,
            trace.start_time >= since,
            trace.deleted_at.is_(None),
            span_is_root_expr(trace),
        )
        .group_by(trace.trace_id)
        .order_by(latest.desc(), models.Trace.trace_id)
        .limit(limit)
        .all()
    )
    return [row.trace_id for row in rows]


def existing_span_keys(db: Session, keys: List[Tuple[str, str]]) -> set[Tuple[str, str]]:
    """The ``(trace_id, span_id)`` pairs of ``keys`` already stored in the bound project."""
    if not keys:
        return set()
    trace_ids = {trace_id for trace_id, _ in keys}
    span_ids = {span_id for _, span_id in keys}
    rows = (
        db.query(models.Trace.trace_id, models.Trace.span_id)
        .filter(models.Trace.trace_id.in_(trace_ids), models.Trace.span_id.in_(span_ids))
        .all()
    )
    wanted = set(keys)
    return {(row.trace_id, row.span_id) for row in rows} & wanted


def move_spans_to_trace(
    db: Session,
    source_trace_id: str,
    target_trace_id: str,
    conversation_id: Optional[str],
    source_attribute: str,
) -> int:
    """Re-file every stored span of ``source_trace_id`` under ``target_trace_id``.

    Joins a conversation turn that arrived under its own trace id onto the
    conversation's first trace. The old id is kept in ``source_attribute``,
    unless the span already carries one from an earlier move.
    Returns the number of spans moved.
    """
    values: Dict[Any, Any] = {
        models.Trace.trace_id: target_trace_id,
        # Left of ||, so a span already moved once keeps the id it first arrived under.
        models.Trace.attributes: func.jsonb_build_object(
            cast(source_attribute, String), cast(source_trace_id, String)
        ).op("||")(models.Trace.attributes),
        models.Trace.source_trace_id: func.coalesce(models.Trace.source_trace_id, source_trace_id),
        models.Trace.updated_at: datetime.now(timezone.utc),
    }
    if conversation_id:
        values[models.Trace.conversation_id] = conversation_id
    moved = bulk_update(
        db,
        models.Trace,
        [models.Trace.trace_id == source_trace_id],
        values,
        synchronize_session=False,
    )
    db.flush()
    if moved:
        # The source trace is empty now; only the target's tree changed.
        owners = (
            db.query(models.Trace.organization_id, models.Trace.project_id)
            .filter(models.Trace.id.in_(moved))
            .distinct()
            .all()
        )
        update_agent_paths(db, [(org, project, target_trace_id) for org, project in owners])
        # After the spans: an evaluation locks its span first, so its rows are committed by
        # now or will be written under the new id.
        for _, project in owners:
            move_trace_rows(db, project, source_trace_id, target_trace_id)
        # The target's usage grows by the moved spans; the emptied source loses its row.
        for org in {org for org, _ in owners}:
            refresh_trace_usage_isolated(db, org, [source_trace_id, target_trace_id])
    return len(moved)


# Deeper than any real span tree; stops the walk if duplicate span ids make a loop.
AGENT_PATH_MAX_DEPTH = 1000

# The SDK's _name for an agent span: the target's name field.
_AGENT_NAME_SQL = f"CASE WHEN span_type = :agent_kind THEN {span_name_field_sql()} END"

# A root is a span whose parent isn't stored in the trace, as tree_builder has it. A span
# the walk never reaches (a parent loop) gets an empty path and isn't a root: no tree shows it.
_UPDATE_AGENT_PATHS = text(
    f"""
    WITH RECURSIVE spans AS (
        SELECT id, organization_id, project_id, trace_id, span_id, parent_span_id,
               {_AGENT_NAME_SQL} AS agent_name
        FROM trace
        WHERE (organization_id, project_id, trace_id) IN (
            SELECT * FROM unnest(
                CAST(:organization_ids AS uuid[]),
                CAST(:project_ids AS uuid[]),
                CAST(:trace_ids AS text[])
            )
        )
    ),
    walk AS (
        SELECT s.id, s.organization_id, s.project_id, s.trace_id, s.span_id, s.agent_name,
               CAST(ARRAY[] AS text[]) AS path, 1 AS depth
        FROM spans s
        WHERE NOT EXISTS (
            SELECT 1 FROM spans p
            WHERE p.organization_id = s.organization_id AND p.project_id = s.project_id
              AND p.trace_id = s.trace_id AND p.span_id = s.parent_span_id
        )
        UNION ALL
        SELECT c.id, c.organization_id, c.project_id, c.trace_id, c.span_id, c.agent_name,
               CASE WHEN w.agent_name IS NULL THEN w.path ELSE w.path || w.agent_name END,
               w.depth + 1
        FROM walk w
        JOIN spans c
          ON c.organization_id = w.organization_id AND c.project_id = w.project_id
         AND c.trace_id = w.trace_id AND c.parent_span_id = w.span_id
        WHERE w.depth < :max_depth
    ),
    paths AS (
        SELECT s.id, coalesce(w.path, CAST(ARRAY[] AS text[])) AS path,
               NOT EXISTS (
                   SELECT 1 FROM spans p
                   WHERE p.organization_id = s.organization_id AND p.project_id = s.project_id
                     AND p.trace_id = s.trace_id AND p.span_id = s.parent_span_id
               ) AS is_root
        FROM spans s LEFT JOIN walk w ON w.id = s.id
    )
    UPDATE trace t SET agent_path = paths.path, is_root = paths.is_root
    FROM paths
    WHERE t.id = paths.id
      AND (t.agent_path IS DISTINCT FROM paths.path OR t.is_root IS DISTINCT FROM paths.is_root)
    """
)


#: A stored trace: its organization, project and trace id.
TraceKey = Tuple[Any, Any, str]


def update_agent_paths(db: Session, traces: Iterable[TraceKey]) -> None:
    """Recompute ``agent_path`` and ``is_root`` for every span of ``traces``, each named by
    its organization, project and trace id, so the statement reads only their rows whatever
    the session's scope.

    A span's path names the agent spans above it, outermost first, the way the SDK's
    ``targets._walk`` does; an agent span is not inside itself. A span is a root when its
    parent isn't stored in the trace. Whole traces, because a child can be stored before its
    parent, which turns it from a root into a child. Call it with the traces' ingest lock held, a
    handful of traces at a time: one project-wide walk takes minutes.
    """
    keys = sorted({(str(org), str(project), trace_id) for org, project, trace_id in traces})
    if not keys:
        return
    organization_ids, project_ids, trace_ids = (list(column) for column in zip(*keys, strict=True))
    db.execute(
        _UPDATE_AGENT_PATHS,
        {
            "organization_ids": organization_ids,
            "project_ids": project_ids,
            "trace_ids": trace_ids,
            "agent_kind": AIAttributes.OPERATION_AGENT_INVOKE,
            "max_depth": AGENT_PATH_MAX_DEPTH,
        },
    )


# What create_trace_spans writes; the rest (created_at, nano_id, defaults) the insert fills.
_SPAN_INSERT_KEYS = (
    "id",
    "trace_id",
    "span_id",
    "parent_span_id",
    "source_trace_id",
    "project_id",
    "organization_id",
    "environment",
    "conversation_id",
    "span_name",
    "span_kind",
    "span_type",
    "start_time",
    "end_time",
    "duration_ms",
    "status_code",
    "status_message",
    "attributes",
    "events",
    "links",
    "resource",
    "test_run_id",
    "test_result_id",
    "test_id",
    "processed_at",
)


def _source_trace_id(attributes: Dict[str, Any]) -> Optional[str]:
    """The trace id a moved span arrived with. An exporter can set the attribute too, so
    anything but a trace id is left out and doesn't fail the batch."""
    value = attributes.get(AISpanAttributes.SOURCE_TRACE_ID)
    return value if isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value) else None


def create_trace_spans(
    db: Session,
    spans: List[OTELSpanCreate],
    organization_id: str,
    existing: Optional[List[models.Trace]] = None,
    before_commit: Optional[Callable[[List[models.Trace]], None]] = None,
) -> List[models.Trace]:
    """
    Create multiple trace spans in the database.

    Args:
        db: Database session
        spans: List of span schemas to create
        organization_id: Organization ID for multi-tenancy
        existing: The stored spans of these traces, when the caller loaded them
            already; used for the duplicate check instead of another query.
        before_commit: Called with the new rows after they are added and before the
            commit, so the caller can fill derived columns into the same INSERT.

    Returns:
        The created rows, attached to the session and still readable after the commit.

    Raises:
        Exception: If database operation fails
    """
    from uuid import UUID as _UUID

    def _safe_uuid(value: Any, field_name: str) -> _UUID | None:
        if not value:
            return None
        if not isinstance(value, str):
            # Attributes are exporter input: an array or number here must not fail the batch.
            logger.warning(f"Non-string test context {field_name}: {value!r}")
            return None
        try:
            return _UUID(value)
        except (ValueError, TypeError):
            logger.warning(f"Invalid UUID in test context {field_name}: {value}")
            return None

    trace_models = []
    # Exporters retry, so a batch can arrive twice. Skip spans already stored in
    # this project and repeats within the batch itself.
    if existing is None:
        seen = existing_span_keys(db, [(span.trace_id, span.span_id) for span in spans])
    else:
        seen = {(row.trace_id, row.span_id) for row in existing}

    for span in spans:
        key = (span.trace_id, span.span_id)
        if key in seen:
            continue
        seen.add(key)
        duration_ms = (span.end_time - span.start_time).total_seconds() * 1000

        test_run_id = span.attributes.get("rhesis.test.run_id")
        test_result_id = span.attributes.get("rhesis.test.result_id")
        test_id = span.attributes.get("rhesis.test.id")

        trace_model = models.Trace(
            id=uuid.uuid4(),
            trace_id=span.trace_id,
            span_id=span.span_id,
            parent_span_id=span.parent_span_id,
            source_trace_id=_source_trace_id(span.attributes),
            project_id=span.project_id,
            organization_id=organization_id,
            environment=clean_strings_recursive(span.environment),
            conversation_id=clean_strings_recursive(span.conversation_id),
            span_name=clean_strings_recursive(span.span_name),
            span_kind=span.span_kind.value,
            span_type=classify_span_type(span.attributes),
            start_time=span.start_time,
            end_time=span.end_time,
            duration_ms=duration_ms,
            status_code=span.status_code.value,
            # Spans carry raw endpoint input and output; PostgreSQL rejects NUL in them.
            status_message=clean_strings_recursive(span.status_message),
            attributes=clean_strings_recursive(span.attributes),
            events=clean_strings_recursive([e.model_dump(mode="json") for e in span.events]),
            links=clean_strings_recursive([link.model_dump(mode="json") for link in span.links]),
            resource=clean_strings_recursive(span.resource),
            test_run_id=_safe_uuid(test_run_id, "test_run_id"),
            test_result_id=_safe_uuid(test_result_id, "test_result_id"),
            test_id=_safe_uuid(test_id, "test_id"),
        )

        trace_models.append(trace_model)

    if before_commit and trace_models:
        before_commit(trace_models)

    prev_expire = db.expire_on_commit
    try:
        if trace_models:
            # One multi-row INSERT. Added to the session instead, each row would be its own
            # statement: the ORM reads server defaults back with RETURNING and can't match
            # GUID keys to rows, so it sends them one at a time. render_nulls keeps a root
            # span (no parent) in the same statement as its children.
            db.execute(
                insert(models.Trace).execution_options(render_nulls=True),
                [{key: getattr(row, key) for key in _SPAN_INSERT_KEYS} for row in trace_models],
            )
            # Attach the rows as stored, without reading them back; a column the insert
            # left to the database (created_at, nano_id) loads if it is read.
            for row in trace_models:
                make_transient_to_detached(row)
                db.add(row)
            # Before the commit, which releases the caller's ingest lock.
            update_agent_paths(
                db, {(row.organization_id, row.project_id, row.trace_id) for row in trace_models}
            )
            refresh_trace_usage_isolated(
                db, organization_id, {row.trace_id for row in trace_models}
            )
        db.expire_on_commit = False
        db.commit()
        return trace_models
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to create trace spans: {e}")
        raise
    finally:
        db.expire_on_commit = prev_expire


def get_trace_by_db_id(
    db: Session,
    trace_db_id: str,
    organization_id: str,
) -> Optional[models.Trace]:
    """Get a single trace span row by its database UUID.

    Raises ``ItemDeletedException`` for a soft-deleted trace.
    """
    from rhesis.backend.app.utils.crud_utils import get_item_detail

    return get_item_detail(db, models.Trace, UUID(trace_db_id), organization_id=organization_id)


def get_trace_by_id(
    db: Session,
    trace_id: str,
    project_id: str,
    organization_id: str,
    eager_load: Optional[List[str]] = None,
) -> List[models.Trace]:
    """
    Get all spans for a trace ID with optional eager loading.

    Args:
        db: Database session
        trace_id: OpenTelemetry trace ID
        project_id: Project ID for access control
        organization_id: Organization ID for multi-tenant security
        eager_load: Optional list of relationship names to eager load. Each
            entry may be a single name ("test_result") or a dotted chain
            ("test_result.test_configuration.endpoint") to eager-load a
            nested relationship in the same query.

    Returns:
        List of Trace models ordered by start_time
    """
    from uuid import UUID

    # Convert organization_id to UUID
    org_uuid = UUID(organization_id)

    builder = QueryBuilder(db, models.Trace).with_custom_filter(
        lambda q: q.filter(
            and_(
                models.Trace.trace_id == trace_id,
                models.Trace.project_id == project_id,
                models.Trace.organization_id == org_uuid,
            )
        )
    )

    options = [
        include(*resolve_chain(models.Trace, relationship.split(".")))
        for relationship in eager_load or ()
    ]
    builder = builder.with_related(*options)

    return builder.with_sorting(sort_by="start_time", secondary_sort_by="id").all()


def _names_the_platform() -> Any:
    """Whether a root span names an endpoint or a test run."""
    return or_(*(models.Trace.attributes.has_key(key) for key in PLATFORM_TURN_ATTRIBUTES))


def _trace_of_app(conversation_spans: Any) -> Any:
    """The conversation's earliest trace without a turn of an endpoint or a test run."""
    return (
        conversation_spans.filter(models.Trace.parent_span_id.is_(None))
        .group_by(models.Trace.trace_id)
        .having(~func.bool_or(_names_the_platform()))
        .order_by(func.min(models.Trace.created_at))
        .limit(1)
    )


def with_platform_turns(db: Session, trace_ids: Iterable[str]) -> Set[str]:
    """Those of *trace_ids* that hold a stored turn of an endpoint or a test run."""
    trace_ids = list(trace_ids)
    if not trace_ids:
        return set()
    rows = db.query(models.Trace.trace_id).filter(
        models.Trace.trace_id.in_(trace_ids),
        models.Trace.parent_span_id.is_(None),
        _names_the_platform(),
    )
    return {trace_id for (trace_id,) in rows.distinct()}


def _trace_of_endpoint(conversation_spans: Any, project_id: str, endpoint_id: Any) -> Any:
    """The conversation's earliest trace with a root span naming this endpoint.

    The conversation's traces are found first, so each one's roots are read once.
    """
    candidates = (
        conversation_spans.with_entities(
            models.Trace.trace_id, func.min(models.Trace.created_at).label("first_at")
        )
        .group_by(models.Trace.trace_id)
        .subquery()
    )
    root = aliased(models.Trace)
    return (
        select(candidates.c.trace_id)
        .join(
            root,
            and_(
                root.trace_id == candidates.c.trace_id,
                root.project_id == project_id,
                root.parent_span_id.is_(None),
                # Writers store str(UUID); a caller's str id may be written another way.
                root.attributes.contains({ENDPOINT_ID_SPAN_ATTRIBUTE: str(UUID(str(endpoint_id)))}),
            ),
        )
        .order_by(candidates.c.first_at)
        .limit(1)
    )


def _trace_id_in(trace_ids: Any) -> Any:
    """Keep rows whose trace is one of *trace_ids* (a select of one column), read once into
    an array. As an IN, the planner guessed a row or two for the list filters' subqueries
    and nested-looped every listed root against every match: 1.8M join rows and 1.5 s for
    an endpoint on 5k traces, 3.8M and 1.2 s for a search."""
    return models.Trace.trace_id == any_(func.array(trace_ids.scalar_subquery()))


def _endpoint_trace_ids(root_filters: list, endpoint_id: UUID) -> Any:
    """The traces of an endpoint: those whose root span names it (production calls through
    ``@endpoint``, or calls the platform made), and those of tests run against it, found
    through their run or, when only that is linked, their result.

    Arms joined by UNION, so each uses its own index: ``ix_trace_endpoint_id`` (see
    ``_names_endpoint``), ``idx_trace_test_run`` and ``ix_trace_test_result_id``. An OR scans
    every root span."""
    trace = models.Trace
    named = select(trace.trace_id).where(
        *root_filters,
        indexed_attribute_text(trace.attributes, ENDPOINT_ID_SPAN_ATTRIBUTE) == str(endpoint_id),
    )
    tested = (
        select(trace.trace_id)
        .join(models.TestRun, trace.test_run_id == models.TestRun.id)
        .join(
            models.TestConfiguration,
            models.TestRun.test_configuration_id == models.TestConfiguration.id,
        )
        .where(*root_filters, models.TestConfiguration.endpoint_id == endpoint_id)
    )
    resulted = (
        select(trace.trace_id)
        .join(models.TestResult, trace.test_result_id == models.TestResult.id)
        .join(
            models.TestConfiguration,
            models.TestResult.test_configuration_id == models.TestConfiguration.id,
        )
        .where(*root_filters, models.TestConfiguration.endpoint_id == endpoint_id)
    )
    return union(named, tested, resulted)


def get_trace_id_for_conversation(
    db: Session,
    conversation_id: str,
    project_id: str,
    organization_id: str,
    endpoint_id: Optional[Any] = None,
    app_only: bool = False,
) -> Optional[str]:
    """
    Get the trace_id associated with a conversation.

    Looks up the earliest trace for the given conversation_id
    to reuse the same trace_id across all turns.

    Args:
        db: Database session
        conversation_id: The conversation identifier
        project_id: Project ID for access control
        organization_id: Organization ID for multi-tenant security
        endpoint_id: When given, only a trace whose root span names this endpoint counts,
            so two endpoints that return the same conversation id keep their own traces
        app_only: Only a trace whose root span names the conversation counts, and none with
            a turn of an endpoint or a test run

    Returns:
        The trace_id string, or None if no trace exists for this conversation
    """
    org_uuid = UUID(organization_id)

    spans = db.query(models.Trace.trace_id).filter(
        models.Trace.conversation_id == conversation_id,
        models.Trace.project_id == project_id,
        models.Trace.organization_id == org_uuid,
    )
    if endpoint_id is not None:
        return db.execute(_trace_of_endpoint(spans, project_id, endpoint_id)).scalar()
    if app_only:
        return _trace_of_app(spans).scalar()
    result = spans.order_by(models.Trace.created_at).limit(1).first()

    return result[0] if result else None


def _build_trace_search_conditions(pattern: str):
    """Case-insensitive substring match across common trace text fields."""
    from rhesis.backend.app.services.invokers.tracing import EndpointAttributes

    attrs = models.Trace.attributes

    esc = "\\"
    return or_(
        models.Trace.trace_id.ilike(pattern, escape=esc),
        models.Trace.span_name.ilike(pattern, escape=esc),
        models.Trace.status_message.ilike(pattern, escape=esc),
        attrs[EndpointAttributes.ENDPOINT_NAME].as_string().ilike(pattern, escape=esc),
        attrs[EndpointAttributes.ENDPOINT_URL].as_string().ilike(pattern, escape=esc),
        attrs[EndpointAttributes.CONVERSATION_INPUT].as_string().ilike(pattern, escape=esc),
        attrs[EndpointAttributes.CONVERSATION_OUTPUT].as_string().ilike(pattern, escape=esc),
        attrs[EndpointAttributes.RESPONSE_OUTPUT_PREVIEW].as_string().ilike(pattern, escape=esc),
        attrs[AISpanAttributes.AGENT_NAME].as_string().ilike(pattern, escape=esc),
        # A conversation turn joined from its own OTLP trace is still found by that id.
        attrs[AISpanAttributes.SOURCE_TRACE_ID].as_string().ilike(pattern, escape=esc),
    )


def _agent_filter(org_uuid, project_id: Optional[str], agents: List[str]):
    """Keep traces in which any span ran one of *agents*.

    The agent name is compared as text, which ix_trace_agent_name serves."""
    agent = aliased(models.Trace)
    scope = [
        agent.organization_id == org_uuid,
        agent.deleted_at.is_(None),
        indexed_attribute_text(agent.attributes, AISpanAttributes.AGENT_NAME).in_(agents),
    ]
    if project_id:
        scope.append(agent.project_id == project_id)
    return _trace_id_in(select(agent.trace_id).where(*scope).distinct())


def list_trace_agents(
    db: Session,
    organization_id: str,
    project_id: Optional[str] = None,
) -> List[str]:
    """Every agent name appearing in a scope's spans, for the traces filter."""
    clauses = [
        models.Trace.organization_id == UUID(str(organization_id)),
        models.Trace.deleted_at.is_(None),
        span_agent_expr().isnot(None),
    ]
    if project_id:
        clauses.append(models.Trace.project_id == project_id)
    rows = db.query(span_agent_expr()).filter(*clauses).distinct().all()
    return sorted(row[0] for row in rows if row[0])


def _model_provider_pairs(db: Session, org_uuid, project_id: Optional[str]) -> list:
    """The scope's distinct (model name, provider as recorded) pairs, from the enrichment
    breakdown stored once per trace."""
    TU = models.TraceUsage
    clauses = [TU.organization_id == org_uuid, TU.enriched_data.isnot(None)]
    if project_id:
        clauses.append(TU.project_id == project_id)
    blobs = select(TU.enriched_data).where(*clauses).subquery("provider_blobs")
    return distinct_breakdown_pairs(db, blobs)


def _provider_filter(db: Session, org_uuid, project_id: Optional[str], providers: List[str]):
    """Keep traces with at least one LLM call served by one of *providers*.

    The provider is not a column and often not recorded anywhere: most breakdown entries
    predate it and are placed from their model name through LiteLLM, which SQL cannot
    call. So the scope's distinct (model, recorded provider) pairs are resolved in Python
    first, and the answer is turned back into a clause over the entries themselves.

    Matched against ``costs.breakdown`` rather than span attributes, because that is
    where the row's own Model column reads from and a filter has to agree with the thing
    beside it. They are not interchangeable: spans on this instance stamp ``openai`` on a
    gemini-2.5-flash call while its breakdown entries record no provider, so the row
    shows gemini. Filtering the attributes returned traces whose Model column disagreed.

    A trace enrichment has not reached has no breakdown and matches nothing, for the same
    reason its Model column is a dash: nobody knows yet.
    """
    wanted = {normalize_provider(name) for name in providers}
    wanted.discard(None)
    if not wanted:
        return false()

    recorded, model_names = set(), set()
    for row in _model_provider_pairs(db, org_uuid, project_id):
        resolved = resolve_provider({AISpanAttributes.MODEL_PROVIDER: row.recorded}, row.model_name)
        if resolved not in wanted:
            continue
        if row.recorded:
            recorded.add(row.recorded)
        else:
            model_names.add(row.model_name)

    return provider_breakdown_clause(models.Trace.enriched_data, recorded, model_names)


def list_trace_providers(
    db: Session,
    organization_id: str,
    project_id: Optional[str] = None,
) -> List[str]:
    """Every LLM provider appearing in a scope's traces, for the filter checklist.

    Built from the same breakdown pairs the filter matches on, so the list never offers a
    provider that selecting would return nothing for.

    No counts. A trace using two models of one provider would be counted once per model,
    and deduplicating that per provider costs another pass for a number nobody needs on a
    checkbox; a wrong count is worse than none.
    """
    from uuid import UUID as _UUID

    return sorted(
        {
            resolve_provider({AISpanAttributes.MODEL_PROVIDER: row.recorded}, row.model_name)
            for row in _model_provider_pairs(db, _UUID(str(organization_id)), project_id)
        }
    )


def query_traces(
    db: Session,
    organization_id: str,
    project_id: Optional[str] = None,
    endpoint_id: Optional[str] = None,
    root_spans_only: bool = True,
    trace_source: TraceSource = TraceSource.ALL,
    trace_type: TraceType = TraceType.ALL,
    environment: Optional[str] = None,
    search: Optional[str] = None,
    span_name: Optional[str] = None,
    status_code: Optional[Union[str, "StatusCode"]] = None,
    start_time_after: Optional[datetime] = None,
    start_time_before: Optional[datetime] = None,
    duration_min_ms: Optional[float] = None,
    duration_max_ms: Optional[float] = None,
    test_run_id: Optional[str] = None,
    test_result_id: Optional[str] = None,
    test_id: Optional[str] = None,
    conversation_id: Optional[str] = None,
    providers: Optional[List[str]] = None,
    agents: Optional[List[str]] = None,
    trace_metrics_status: Optional[str] = None,
    sort_by: Optional[str] = None,
    sort_order: str = "desc",
    limit: int = 100,
    offset: int = 0,
) -> List[TraceRow]:
    """
    Query traces with filters and eager load nested relationships.

    Returns a list of ``TraceRow`` (see its fields above). ``total`` is the
    matching row count before LIMIT/OFFSET, for pagination, computed with a SQL
    window function (COUNT(*) OVER()) in the same query.

    When root_spans_only=True, conversation traces that share a trace_id
    across multiple turns are deduplicated — only the latest turn's root
    span is returned. Either way each row comes with its trace's first root as
    ``first_root``, which carries the trace's verdict and annotations, and the
    ``trace_metrics_status`` filter reads it.

    Raises:
        HTTPException: 400 if any UUID parameter is malformed
    """
    from uuid import UUID

    from sqlalchemy.orm import aliased, joinedload

    # Convert organization_id to UUID
    org_uuid = UUID(organization_id)

    # -- Column 1: the Trace object itself (ORM model)
    # -- Column 2: span_count — how many spans share this trace_id
    #    Computed as a correlated subquery so we get it in one round-trip.
    InnerTrace = aliased(models.Trace)
    span_count_col = (
        select(func.count(InnerTrace.id))
        .where(
            and_(
                InnerTrace.trace_id == models.Trace.trace_id,
                InnerTrace.organization_id == org_uuid,
            )
        )
        .scalar_subquery()
    )

    # -- Column 3: llm_tokens — tokens over this trace's llm.invoke spans.
    #    The pre-enrichment fallback: enrichment is dispatched asynchronously after
    #    ingest, so a freshly ingested trace has no enriched_data and would
    #    otherwise list as 0 while the detail endpoint reported the real figure.
    #    The llm.invoke filter is the same one enrichment applies, so the two
    #    numbers agree instead of double-counting aggregate-reporting frameworks.
    llm_tokens_col = (
        select(func.coalesce(func.sum(span_total_tokens_expr(InnerTrace.attributes)), 0))
        .where(
            and_(
                InnerTrace.trace_id == models.Trace.trace_id,
                InnerTrace.organization_id == org_uuid,
                InnerTrace.attributes[AISpanAttributes.OPERATION_TYPE].as_string()
                == AISpanAttributes.OPERATION_LLM_INVOKE,
            )
        )
        .scalar_subquery()
    )

    # -- Column 4: total — total matching rows *before* LIMIT/OFFSET
    #    Uses a window function so pagination total comes from the same query.
    total_col = func.count().over().label("total_count")

    tags_count_col = (
        select(func.count(models.TaggedItem.id))
        .where(
            and_(
                models.TaggedItem.entity_id == models.Trace.id,
                models.TaggedItem.entity_type == models.Trace.__name__,
                models.TaggedItem.deleted_at.is_(None),
            )
        )
        .scalar_subquery()
    )
    comments_count_col = (
        select(func.count(models.Comment.id))
        .where(
            and_(
                models.Comment.entity_id == models.Trace.id,
                models.Comment.entity_type == models.Trace.__name__,
                models.Comment.deleted_at.is_(None),
            )
        )
        .scalar_subquery()
    )

    query = (
        db.query(
            models.Trace,
            span_count_col,
            total_col,
            tags_count_col,
            comments_count_col,
            llm_tokens_col,
        )
        .filter(models.Trace.organization_id == org_uuid)
        .options(
            # Each row's usage reads it; loaded lazily it would be a query per row.
            undefer(models.Trace.enriched_data),
            # Scoped to what the loop below actually reads off this chain (existence
            # down to endpoint.id/name) -- the full row would carry each trace's
            # TestResult.test_output/test_metrics (the whole multi-turn
            # conversation, for every row of every list request) just to report an
            # endpoint name.
            joinedload(models.Trace.test_result)
            .load_only(models.TestResult.id, models.TestResult.test_configuration_id)
            .joinedload(models.TestResult.test_configuration)
            .load_only(models.TestConfiguration.id)
            .joinedload(models.TestConfiguration.endpoint)
            .load_only(models.Endpoint.id, models.Endpoint.name),
            joinedload(models.Trace.trace_metrics_status),
            *_annotation_loads(),
        )
    )

    root_filters = [
        models.Trace.parent_span_id.is_(None),
        models.Trace.organization_id == org_uuid,
    ]
    if project_id:
        root_filters.append(models.Trace.project_id == project_id)
    # Every row's verdict is its trace's, from the trace's first root, so it is the same on
    # each span of the trace and on each turn of a conversation.
    first_roots = _first_root_per_trace(db, root_filters)

    # Filter by trace source
    if trace_source == TraceSource.TEST:
        query = query.filter(models.Trace.test_run_id.isnot(None))
    elif trace_source == TraceSource.OPERATION:
        query = query.filter(models.Trace.test_run_id.is_(None))
    # If TraceSource.ALL, no additional filter needed

    # Add project_id filter only if specified
    if project_id:
        query = query.filter(models.Trace.project_id == project_id)

    if environment:
        query = query.filter(models.Trace.environment == environment)

    if span_name and not (search and search.strip()):
        query = query.filter(models.Trace.span_name == span_name)

    if status_code:
        # Convert enum to value if needed
        status_value = status_code.value if isinstance(status_code, Enum) else status_code
        query = query.filter(models.Trace.status_code == status_value)

    if start_time_after:
        query = query.filter(models.Trace.start_time >= start_time_after)

    if start_time_before:
        query = query.filter(models.Trace.start_time <= start_time_before)

    if duration_min_ms is not None:
        query = query.filter(models.Trace.duration_ms >= duration_min_ms)

    if duration_max_ms is not None:
        query = query.filter(models.Trace.duration_ms <= duration_max_ms)

    # Test execution filters - validate UUIDs before using
    test_run_uuid = validate_uuid_param(test_run_id, "test_run_id")
    if test_run_uuid:
        query = query.filter(models.Trace.test_run_id == test_run_uuid)

    test_result_uuid = validate_uuid_param(test_result_id, "test_result_id")
    if test_result_uuid:
        query = query.filter(models.Trace.test_result_id == test_result_uuid)

    test_id_uuid = validate_uuid_param(test_id, "test_id")
    if test_id_uuid:
        query = query.filter(models.Trace.test_id == test_id_uuid)

    if conversation_id:
        query = query.filter(models.Trace.conversation_id == conversation_id)

    if providers:
        query = query.filter(_provider_filter(db, org_uuid, project_id, providers))
    # Filters on the trace as a whole (any of its spans matches). With root_spans_only they
    # narrow the per-trace dedup below, which the planner sizes well, rather than the outer
    # query: there its guess of a row or two for them nested-looped the dedup's every root.
    trace_set = _trace_set_filters(
        db, org_uuid, project_id, root_filters, endpoint_id, search, agents
    )

    if root_spans_only:
        query = query.filter(models.Trace.parent_span_id.is_(None))

        # Deduplicate by trace_id.
        #
        # Why this is needed: in multi-turn conversations, each turn produces
        # its own root span, but they all share the same trace_id. Without
        # dedup, the list would show the same trace once per turn.
        #
        # How it works: DISTINCT ON (trace_id) keeps one row per trace_id —
        # the one with the latest start_time (most recent turn). The result
        # is a set of row IDs that the outer query filters against.
        #
        # The subquery must include the same scoping filters as the outer
        # query (at minimum project_id) so DISTINCT ON picks a row that
        # the outer query can actually see.  Without this, a trace_id
        # shared across projects could cause the selected row to be
        # filtered out, making the trace disappear from results.
        latest_root_per_trace = (
            db.query(models.Trace.id)
            .filter(*root_filters, *trace_set)
            .distinct(models.Trace.trace_id)
            .order_by(models.Trace.trace_id, desc(models.Trace.start_time))
            .subquery()
        )
        query = query.filter(models.Trace.id.in_(select(latest_root_per_trace.c.id)))
    else:
        query = query.filter(*trace_set)

    # Trace type filter (single-turn vs multi-turn)
    if trace_type == TraceType.MULTI_TURN:
        query = query.filter(models.Trace.conversation_id.isnot(None))
    elif trace_type == TraceType.SINGLE_TURN:
        query = query.filter(models.Trace.conversation_id.is_(None))

    if trace_metrics_status:
        query = _filter_by_status(query, trace_metrics_status, org_uuid, first_roots)

    query = query.order_by(
        *_trace_sort_clauses(sort_by, sort_order, span_count_col, llm_tokens_col)
    )

    results = query.limit(limit).offset(offset).all()
    first_root_by_trace = _load_first_roots(db, first_roots, [r[0] for r in results])
    return [
        TraceRow(
            trace=r[0],
            span_count=r[1],
            total=r[2],
            tags_count=r[3],
            comments_count=r[4],
            llm_tokens=int(r[5] or 0),
            first_root=first_root_by_trace.get(r[0].trace_id),
        )
        for r in results
    ]


def _trace_set_filters(
    db: Session,
    org_uuid,
    project_id: Optional[str],
    root_filters: list,
    endpoint_id: Optional[str],
    search: Optional[str],
    agents: Optional[List[str]],
) -> list:
    """The traces list's filters on a trace as a whole: its endpoint, a search over its
    spans, and the agents it ran."""
    clauses = []
    endpoint_uuid = validate_uuid_param(endpoint_id, "endpoint_id") if endpoint_id else None
    if endpoint_uuid:
        endpoint_traces = _endpoint_trace_ids(root_filters, endpoint_uuid).subquery()
        clauses.append(_trace_id_in(select(endpoint_traces.c.trace_id)))
    if search and search.strip():
        pattern = f"%{escape_like_pattern(search.strip())}%"
        search_filters = [
            models.Trace.organization_id == org_uuid,
            _build_trace_search_conditions(pattern),
        ]
        if project_id:
            search_filters.append(models.Trace.project_id == project_id)
        matching_trace_ids = (
            db.query(models.Trace.trace_id).filter(*search_filters).distinct().subquery()
        )
        clauses.append(_trace_id_in(select(matching_trace_ids.c.trace_id)))
    if agents:
        clauses.append(_agent_filter(org_uuid, project_id, agents))
    return clauses


def _filter_by_status(query, status_name: str, org_uuid, first_roots):
    """Keep traces whose trace-metrics status (Pass / Fail / Error) has this name.

    The status is the trace's first root's: the conversation evaluation writes it there
    only, and an annotation on the trace overrides it there. An IN subquery rather than a
    scalar, since an org can hold the same status name for several entity types (e.g. more
    than one "Error" row).
    """
    matching_status_ids = select(models.Status.id).where(
        models.Status.name == status_name,
        models.Status.organization_id == org_uuid,
    )
    return query.filter(
        models.Trace.trace_id.in_(
            select(first_roots.c.trace_id).where(
                first_roots.c.trace_metrics_status_id.in_(matching_status_ids)
            )
        )
    )


def _load_first_roots(db: Session, first_roots, listed: List[models.Trace]) -> dict:
    """The first root of each listed trace, by trace_id.

    One light query for their ids, then one for the rows not already on the page: a
    single-root trace, or a span listed next to its root, is not reloaded.
    """
    from sqlalchemy.orm import joinedload

    if not listed:
        return {}
    first_root_ids = dict(
        db.query(first_roots.c.trace_id, first_roots.c.id)
        .filter(first_roots.c.trace_id.in_({t.trace_id for t in listed}))
        .all()
    )
    on_page = {t.id: t for t in listed}
    by_trace = {
        trace_id: on_page[row_id]
        for trace_id, row_id in first_root_ids.items()
        if row_id in on_page
    }
    missing = [row_id for row_id in first_root_ids.values() if row_id not in on_page]
    if missing:
        rows = (
            db.query(models.Trace)
            .filter(models.Trace.id.in_(missing))
            .options(
                joinedload(models.Trace.trace_metrics_status),
                *_annotation_loads(),
            )
            .all()
        )
        by_trace.update({row.trace_id: row for row in rows})
    return by_trace


def _annotation_loads() -> list:
    # last_annotation reads each annotation's author and status, one query apiece
    # per annotation unless they are loaded with it.
    from sqlalchemy.orm import selectinload

    return [
        selectinload(models.Trace.annotations).selectinload(models.Annotation.user),
        selectinload(models.Trace.annotations).selectinload(models.Annotation.status),
    ]


# ============================================================================
# Spans list (one row per span)
# ============================================================================


class TraceContext(NamedTuple):
    """Trace-level fields shown on each span row, read off the trace's roots."""

    trace_name: Optional[str]
    conversation_id: Optional[str]
    test_run_id: Optional[str]
    test_result_id: Optional[str]
    test_id: Optional[str]


class SpanFacetCounts(NamedTuple):
    span_types: list
    span_names: list
    span_names_truncated: bool
    models: list
    agents: list


def _span_provider_clause(db: Session, org_uuid, project_id: Optional[str], providers: List[str]):
    """Keep spans served by one of *providers*, resolved the way the row's column is.

    Same approach as ``_provider_filter``: the scope's distinct (model, recorded
    provider) pairs are resolved in Python, then turned back into a clause.
    """
    wanted = {normalize_provider(name) for name in providers}
    wanted.discard(None)
    if not wanted:
        return false()

    entry = span_breakdown_entry()
    model = span_model_expr(entry)
    recorded_col = span_recorded_provider_expr(entry)
    pairs = (
        db.query(model.label("model_name"), recorded_col.label("recorded"))
        .filter(*span_scope(models.Trace, org_uuid, project_id), model.isnot(None))
        .distinct()
        .all()
    )

    recorded, model_names = set(), set()
    for row in pairs:
        resolved = resolve_provider({AISpanAttributes.MODEL_PROVIDER: row.recorded}, row.model_name)
        if resolved not in wanted:
            continue
        if row.recorded:
            recorded.add(row.recorded)
        else:
            model_names.add(row.model_name)
    return provider_clause(recorded, model_names)


def _without_jit_for_a_target(db: Session, filters: SpanFilters) -> None:
    """A target's fallbacks for spans not backfilled yet (the walk up for ``within``, the
    parent lookup for roots) are costed as if every row ran them, so JIT kicks in and its
    compile alone takes ~150 ms on a query that runs in 1. Off for this transaction only."""
    if filters.target is not None:
        db.execute(select(func.set_config("jit", "off", True)))


def _span_clauses(db: Session, org_uuid, project_id: Optional[str], filters: SpanFilters) -> list:
    _without_jit_for_a_target(db, filters)
    clauses = span_filter_clauses(org_uuid, project_id, filters)
    if filters.providers:
        clauses.append(_span_provider_clause(db, org_uuid, project_id, filters.providers))
    return clauses


#: The attribute naming what a span did, in the order a span list shows it.
_SPAN_NAME_KEYS = (
    AISpanAttributes.TOOL_NAME,
    AISpanAttributes.AGENT_NAME,
    AISpanAttributes.MODEL_NAME,
)


def query_spans(
    db: Session,
    organization_id: str,
    project_id: Optional[str],
    filters: SpanFilters,
    sort_by: Optional[str] = None,
    sort_order: str = "desc",
    limit: int = 100,
    offset: int = 0,
) -> Tuple[list, int]:
    """One page of spans matching *filters*, and the total before paging.

    Two steps: sort and page on ids, then read the display columns for that page only.
    The model/provider/cost columns unpack the enrichment blob per span, and doing that
    for every matching row just to throw most of them away is the expensive part.
    """
    org_uuid = UUID(organization_id)
    trace = models.Trace
    clauses = _span_clauses(db, org_uuid, project_id, filters)

    page = (
        db.query(trace.id, func.count().over().label("total"))
        .filter(*clauses)
        .order_by(*span_sort_clauses(sort_by, sort_order))
        .limit(limit)
        .offset(offset)
        .all()
    )
    if not page:
        total = db.query(func.count(trace.id)).filter(*clauses).scalar() if offset else 0
        return [], total

    entry = span_breakdown_entry()
    input_tokens, output_tokens, total_tokens = span_token_columns()
    ids = [row.id for row in page]
    rows = (
        db.query(
            trace.id,
            trace.span_id,
            trace.trace_id,
            trace.parent_span_id,
            trace.project_id,
            trace.span_name,
            trace.span_type,
            trace.start_time,
            trace.duration_ms,
            trace.status_code,
            trace.environment,
            trace.conversation_id,
            span_model_expr(entry).label("model"),
            span_recorded_provider_expr(entry).label("recorded_provider"),
            input_tokens.label("input_tokens"),
            output_tokens.label("output_tokens"),
            total_tokens.label("total_tokens"),
            span_cost_expr(entry).label("cost_usd"),
            span_is_root_expr(trace).label("is_root"),
            (trace.attributes[AISpanAttributes.SPAN_SOURCE].astext == REPORTED_SPAN_SOURCE).label(
                "reported"
            ),
            func.coalesce(*(trace.attributes[key].astext for key in _SPAN_NAME_KEYS)).label("name"),
        )
        .filter(trace.id.in_(ids))
        .all()
    )
    by_id = {row.id: row for row in rows}
    return [by_id[span_id] for span_id in ids if span_id in by_id], page[0].total


def trace_context_for(
    db: Session, organization_id: str, project_id: Optional[str], trace_ids: List[str]
) -> Dict[str, TraceContext]:
    """Name, conversation and test ids for each trace.

    A multi-turn trace has one root per turn; the first one names it. The ids can be
    missing on some rows of a trace, so each comes from whichever row has one -- the
    same rows the trace-level filters match on.
    """
    if not trace_ids:
        return {}
    trace = models.Trace
    scope = span_scope(trace, UUID(organization_id), project_id) + [trace.trace_id.in_(trace_ids)]

    names = dict(
        db.query(trace.trace_id, trace.span_name)
        .filter(*scope, trace.parent_span_id.is_(None))
        .distinct(trace.trace_id)
        .order_by(trace.trace_id, trace.start_time)
        .all()
    )

    # Postgres has no max() for uuid; as text it picks the one non-null value.
    def any_value(column):
        return func.max(cast(column, String))

    ids = (
        db.query(
            trace.trace_id,
            any_value(trace.conversation_id).label("conversation_id"),
            any_value(trace.test_run_id).label("test_run_id"),
            any_value(trace.test_result_id).label("test_result_id"),
            any_value(trace.test_id).label("test_id"),
        )
        .filter(*scope)
        .group_by(trace.trace_id)
        .all()
    )
    return {
        row.trace_id: TraceContext(
            trace_name=names.get(row.trace_id),
            conversation_id=row.conversation_id,
            test_run_id=row.test_run_id,
            test_result_id=row.test_result_id,
            test_id=row.test_id,
        )
        for row in ids
    }


def span_facets(
    db: Session,
    organization_id: str,
    project_id: Optional[str],
    filters: SpanFilters,
    name_limit: int = 100,
) -> SpanFacetCounts:
    """Span types, names and models with counts, busiest first.

    Each facet applies every filter but its own, so picking one type still lists the
    others to add.
    """
    org_uuid = UUID(organization_id)
    _without_jit_for_a_target(db, filters)
    by_provider = (
        [_span_provider_clause(db, org_uuid, project_id, filters.providers)]
        if filters.providers
        else []
    )

    def counts(expression, skip: str, limit: Optional[int] = None) -> list:
        clauses = span_filter_clauses(org_uuid, project_id, filters, skip={skip})
        values = db.query(expression.label("value")).filter(*clauses, *by_provider).subquery()
        query = (
            db.query(values.c.value, func.count().label("count"))
            .filter(values.c.value.isnot(None))
            .group_by(values.c.value)
            .order_by(desc("count"), values.c.value)
        )
        return query.limit(limit).all() if limit else query.all()

    names = counts(models.Trace.span_name, SKIP_SPAN_NAME, name_limit + 1)
    return SpanFacetCounts(
        span_types=counts(models.Trace.span_type, SKIP_SPAN_TYPE),
        span_names=names[:name_limit],
        span_names_truncated=len(names) > name_limit,
        models=counts(span_model_expr(span_breakdown_entry()), SKIP_MODEL),
        agents=counts(span_agent_expr(), SKIP_AGENT),
    )


class AttributeSample(NamedTuple):
    """Which spans the attribute catalogue reads, and how much of each key it returns."""

    since: datetime
    kind: Optional[str]
    sample_size: int
    attribute_limit: int
    value_limit: int
    value_length: int


#: How much of an attribute value the catalogue hashes to tell values apart.
ATTRIBUTE_VALUE_HASH_LENGTH = 1000


@contextmanager
def statement_time_limit(db: Session, milliseconds: int) -> Iterator[None]:
    """Cancel any statement in the block that runs past ``milliseconds``.

    Use it inside a savepoint (``db.begin_nested()``): on success the previous limit is put
    back; on an error the savepoint's rollback puts it back."""
    previous = db.execute(text("SELECT current_setting('statement_timeout')")).scalar()
    db.execute(
        text("SELECT set_config('statement_timeout', :limit, true)"),
        {"limit": f"{milliseconds}ms"},
    )
    yield
    db.execute(text("SELECT set_config('statement_timeout', :limit, true)"), {"limit": previous})


def _window_kinds(clauses: list):
    """The span kinds in the window, as a loose index scan over (project, span_type, start_time).

    Span kinds are open-ended (any ``ai.operation.type``), so they are read, not listed.
    A plain DISTINCT reads every span in the window; this jumps from one kind to the
    next, one index probe each.
    """
    trace = models.Trace
    first = select(trace.span_type.label("kind")).where(*clauses).order_by(trace.span_type)
    kinds = first.limit(1).cte("window_kinds", recursive=True)
    following = (
        select(trace.span_type)
        .where(*clauses, trace.span_type > kinds.c.kind)
        .order_by(trace.span_type)
        .limit(1)
        .scalar_subquery()
    )
    return kinds.union_all(select(following).where(kinds.c.kind.isnot(None)))


def _attribute_sample(org_uuid, project_id: Optional[str], sample: AttributeSample):
    """The most recent spans of each kind, with one (kind, key, text value) row per attribute.

    Sampled per kind, so a rare kind isn't crowded out by the busy ones.
    """
    trace = models.Trace
    clauses = span_scope(trace, org_uuid, project_id) + [trace.start_time >= sample.since]
    if sample.kind:
        clauses.append(trace.span_type == sample.kind)
    kinds = _window_kinds(clauses)
    recent = (
        select(trace.attributes)
        .where(*clauses, trace.span_type == kinds.c.kind)
        .order_by(trace.start_time.desc())
        .limit(sample.sample_size)
        .lateral("recent")
    )
    spans = (
        select(kinds.c.kind, recent.c.attributes)
        .select_from(kinds.join(recent, true()))
        .where(kinds.c.kind.isnot(None))
        .cte("sample")
    )
    # jsonb_each raises on anything but an object, so a malformed row reads as empty.
    attributes = case(
        (func.jsonb_typeof(spans.c.attributes) == "object", spans.c.attributes),
        else_=cast(literal("{}"), JSONB),
    )
    entry = (
        func.jsonb_each(attributes)
        .table_valued(column("key", Text), column("value", JSONB))
        .lateral("entry")
    )
    # The value as text, so "5" and 5 count as one value, as conditions compare them.
    value = entry.c.value.op("#>>")(literal_column("'{}'"))
    pairs = (
        select(
            spans.c.kind,
            entry.c.key,
            func.jsonb_typeof(entry.c.value).label("type"),
            # Values are counted by hash and carried only as long as shown (plus one
            # character to tell a cut value apart), so the sorts stay small. The hash reads
            # the first ATTRIBUTE_VALUE_HASH_LENGTH characters, so a 100 kB prompt isn't
            # hashed whole; values alike that far count as one.
            func.md5(
                func.left(value, max(ATTRIBUTE_VALUE_HASH_LENGTH, sample.value_length + 1))
            ).label("value_hash"),
            func.left(value, sample.value_length + 1).label("value"),
        )
        .select_from(spans.join(entry, true()))
        .cte("pairs")
    )
    return spans, pairs


def span_attribute_stats(
    db: Session, organization_id: str, project_id: Optional[str], sample: AttributeSample
) -> list:
    """Attribute keys per span kind over a sample of recent spans, counted in SQL.

    One row per (kind, key), keys ordered by how many spans carry them and capped at
    ``attribute_limit`` per kind. A kind whose spans carry no attributes gets one row
    with ``key`` NULL. ``top_values`` is a JSON list of ``{value, count, truncated}``.
    """
    spans, pairs = _attribute_sample(UUID(organization_id), project_id, sample)
    kinds = select(spans.c.kind, func.count().label("spans")).group_by(spans.c.kind).cte("kinds")
    carried = func.count()
    keys = (
        select(
            pairs.c.kind,
            pairs.c.key,
            carried.label("count"),
            func.count(distinct(pairs.c.value_hash)).label("distinct_values"),
            func.array_agg(distinct(pairs.c.type)).label("types"),
            func.row_number()
            .over(partition_by=pairs.c.kind, order_by=(carried.desc(), pairs.c.key))
            .label("rank"),
        )
        .group_by(pairs.c.kind, pairs.c.key)
        .cte("keys")
    )
    seen = func.count()
    shown = func.min(pairs.c.value)
    value_counts = (
        select(
            pairs.c.kind,
            pairs.c.key,
            shown.label("value"),
            seen.label("count"),
            func.row_number()
            .over(partition_by=(pairs.c.kind, pairs.c.key), order_by=(seen.desc(), shown))
            .label("rank"),
        )
        .where(pairs.c.value_hash.isnot(None))
        .group_by(pairs.c.kind, pairs.c.key, pairs.c.value_hash)
        .cte("value_counts")
    )
    top = (
        select(
            value_counts.c.kind,
            value_counts.c.key,
            func.jsonb_agg(
                aggregate_order_by(
                    func.jsonb_build_object(
                        "value",
                        func.left(value_counts.c.value, sample.value_length),
                        "count",
                        value_counts.c.count,
                        "truncated",
                        func.length(value_counts.c.value) > sample.value_length,
                    ),
                    value_counts.c.rank,
                )
            ).label("top_values"),
        )
        .where(value_counts.c.rank <= sample.value_limit)
        .group_by(value_counts.c.kind, value_counts.c.key)
        .cte("top")
    )
    statement = (
        select(
            kinds.c.kind,
            kinds.c.spans,
            keys.c.key,
            keys.c.count,
            keys.c.distinct_values,
            keys.c.types,
            top.c.top_values,
        )
        .select_from(
            kinds.outerjoin(
                keys, and_(keys.c.kind == kinds.c.kind, keys.c.rank <= sample.attribute_limit)
            ).outerjoin(top, and_(top.c.kind == keys.c.kind, top.c.key == keys.c.key))
        )
        .order_by(kinds.c.spans.desc(), kinds.c.kind, keys.c.rank)
    )
    # The planner guesses 100 rows per jsonb_each and per kind, so the cost looks huge
    # and JIT kicks in: ~1.5 s instead of ~0.5 s on 15k sampled spans. Off for this
    # transaction only.
    db.execute(select(func.set_config("jit", "off", True)))
    return db.execute(statement).all()


def mark_trace_processed(
    db: Session,
    trace_id: str,
    enriched_data: dict,
    commit: bool = True,
) -> int:
    """Store a stored trace's enrichment and stamp its unprocessed spans as processed.

    The blob goes once onto the trace's usage row, whose figures are then refreshed.

    Args:
        db: Database session
        trace_id: OpenTelemetry trace ID
        enriched_data: Enriched attributes to store
        commit: False leaves the write in the caller's transaction, e.g. to commit it
            with the spans being inserted while the trace's ingest lock is held.

    Returns:
        Number of spans stamped
    """
    span = (
        db.query(models.Trace.organization_id, models.Trace.project_id, models.Trace.test_run_id)
        .filter(models.Trace.trace_id == trace_id)
        .order_by(models.Trace.test_run_id.is_(None))
        .first()
    )
    if span is None:
        return 0
    store_trace_enrichment(
        db, span.organization_id, [(trace_id, span.project_id, span.test_run_id, enriched_data)]
    )
    ids = bulk_update(
        db,
        models.Trace,
        [models.Trace.trace_id == trace_id, models.Trace.processed_at.is_(None)],
        {"processed_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc)},
    )
    refresh_trace_usage_isolated(db, span.organization_id, [trace_id])

    if commit:
        db.commit()
    return len(ids)


def update_traces_with_test_result_id(
    db: Session,
    test_run_id: str,
    test_id: str,
    test_configuration_id: str,
    test_result_id: str,
    organization_id: str,
    trial_index: int = 0,
) -> int:
    """
    Update test_result_id for all traces matching the test execution context.

    This links traces to their test result record after the test completes.
    Works for all trace sources:
    - SDK automatic tracing (spans sent from client)
    - REST/WebSocket manual tracing (spans created by backend)

    Args:
        db: Database session
        test_run_id: Test run UUID string
        test_id: Test UUID string
        test_configuration_id: Test configuration UUID string
        test_result_id: Test result UUID string to set
        organization_id: Organization UUID string for multi-tenancy

    Returns:
        Number of spans updated
    """
    logger.debug(
        f"[TRACE_LINKING] Starting trace linking for test_result_id={test_result_id}, "
        f"test_run_id={test_run_id}, test_id={test_id}, "
        f"test_configuration_id={test_configuration_id}, organization_id={organization_id}"
    )

    # Convert string UUIDs to UUID objects
    test_run_uuid = uuid.UUID(test_run_id)
    test_id_uuid = uuid.UUID(test_id)
    test_config_uuid = uuid.UUID(test_configuration_id)
    test_result_uuid = uuid.UUID(test_result_id)
    org_uuid = uuid.UUID(organization_id)

    result = len(
        bulk_update(
            db,
            models.Trace,
            [
                models.Trace.test_run_id == test_run_uuid,
                models.Trace.test_id == test_id_uuid,
                models.Trace.organization_id == org_uuid,
                # test_configuration_id is only stored in the span attributes
                models.Trace.attributes[
                    TestExecutionContext.SpanAttributes.TEST_CONFIGURATION_ID
                ].astext
                == str(test_config_uuid),
                # Spans of trial 0 may carry no trial attribute.
                func.coalesce(
                    models.Trace.attributes[TestExecutionContext.SpanAttributes.TRIAL_INDEX].astext,
                    models.Trace.attributes[
                        TestExecutionContext.SpanAttributes.TRIAL_INDEX_0_24
                    ].astext,
                    "0",
                )
                == str(trial_index),
                # Only update if test_result_id is NULL (idempotent)
                models.Trace.test_result_id.is_(None),
            ],
            {
                "test_result_id": test_result_uuid,
                "updated_at": datetime.now(timezone.utc),
            },
            synchronize_session=False,
        )
    )

    # Flush to make changes visible within the current transaction
    # The context manager (get_db_with_tenant_variables) handles the final commit
    db.flush()

    logger.debug(f"[TRACE_LINKING] Updated {result} traces with test_result_id={test_result_id}")

    return result


def update_conversation_id_for_trace(
    db: Session,
    trace_id: str,
    conversation_id: str,
    organization_id: str,
) -> int:
    """
    Retroactively set conversation_id on all spans of a trace.

    Used when the first turn of a conversation has no conversation_id
    at invocation time (stateful endpoints generate the ID in their
    response). After the response is processed, this function stamps
    the discovered conversation_id onto the already-stored trace spans.

    Only updates spans where conversation_id IS NULL to avoid
    overwriting intentionally set values.

    Returns the number of rows updated.
    """
    org_uuid = UUID(organization_id)

    count = len(
        bulk_update(
            db,
            models.Trace,
            [
                models.Trace.trace_id == trace_id,
                models.Trace.organization_id == org_uuid,
                models.Trace.conversation_id.is_(None),
            ],
            {
                models.Trace.conversation_id: conversation_id,
                models.Trace.updated_at: datetime.now(timezone.utc),
            },
            synchronize_session=False,
        )
    )

    db.flush()

    logger.debug(
        f"[TRACE_LINKING] Updated {count} spans with "
        f"conversation_id={conversation_id} for trace_id={trace_id}"
    )

    return count


def set_conversation_output(db: Session, span_row_id: Any, output: str) -> int:
    """Set ``rhesis.conversation.output`` on a stored span. Returns 0 if it is gone.

    Merged in SQL, so an attribute written since the row was read stays. The caller commits."""
    reply = func.jsonb_build_object(
        ConversationContext.SpanAttributes.CONVERSATION_OUTPUT, clean_strings_recursive(output)
    )
    ids = bulk_update(
        db,
        models.Trace,
        [models.Trace.id == span_row_id],
        {"attributes": models.Trace.attributes.op("||", return_type=JSONB)(reply)},
    )
    return len(ids)


# ---------------------------------------------------------------
# Trace metrics CRUD helpers
# ---------------------------------------------------------------


def _with_metrics_key(section: TraceMetricsSection, value: dict):
    """``trace_metrics`` with *section* set to *value*, merged in SQL.

    Turn and conversation evaluations write different keys of the same column and can
    finish at once; merging in the UPDATE keeps both, where read-modify-write in Python
    would let the later one drop the other's key. It also saves reading the rows first.
    """
    return func.coalesce(models.Trace.trace_metrics, cast({}, JSONB)).op("||", return_type=JSONB)(
        func.jsonb_build_object(section.value, cast(value, JSONB))
    )


def without_metrics_key(column, section: TraceMetricsSection):
    """*column* (a ``trace_metrics`` JSONB) without *section*, NULL when nothing is left."""
    return func.nullif(column.op("-", return_type=JSONB)(section.value), cast({}, JSONB))


def _metrics_update_values(
    section: TraceMetricsSection, metrics: dict, processed_at: Optional[datetime]
) -> Dict[Any, Any]:
    now = datetime.now(timezone.utc)
    return {
        "trace_metrics": _with_metrics_key(section, metrics),
        "trace_metrics_processed_at": processed_at or now,
        "updated_at": now,
    }


def update_trace_turn_metrics(
    db: Session,
    span_id: str,
    turn_metrics: dict,
    processed_at: Optional[datetime] = None,
) -> int:
    """Set trace_metrics.turn_metrics on one span row, keeping conversation_metrics. The
    caller sets the verdict and commits."""
    values = _metrics_update_values(TraceMetricsSection.TURN, turn_metrics, processed_at)
    ids = bulk_update(db, models.Trace, [models.Trace.id == span_id], values)
    return len(ids)


def _trace_scope(span: models.Trace) -> List[Any]:
    """Criteria for the rows of *span*'s trace, in its org and project."""
    return [
        models.Trace.organization_id == span.organization_id,
        models.Trace.project_id == span.project_id,
        models.Trace.trace_id == span.trace_id,
    ]


class NotFirstRootError(ValueError):
    """The span isn't its trace's first root, usually because an earlier root arrived
    after the caller read the roots: reading them again finds the real one."""


def require_first_root(db: Session, span: models.Trace) -> None:
    """Raise NotFirstRootError unless *span* is its trace's first root (earliest root by
    ``start_time``, then ``id``): conversation results written elsewhere would land on the
    wrong span and drop the real ones."""
    actual = (
        db.query(models.Trace.id)
        .filter(*_trace_scope(span), models.Trace.parent_span_id.is_(None))
        .order_by(asc(models.Trace.start_time), asc(models.Trace.id))
        .first()
    )
    if actual is None or actual[0] != span.id:
        raise NotFirstRootError(f"Span {span.id} is not the first root of trace {span.trace_id}")


def update_trace_conversation_metrics(
    db: Session,
    first_root: models.Trace,
    conversation_metrics: dict,
    processed_at: Optional[datetime] = None,
) -> int:
    """Set trace_metrics.conversation_metrics on the trace's first root span, its one home.

    Keeps the span's turn_metrics. Any copy on the trace's other spans (such as a root that
    stopped being first when an earlier turn arrived late) is dropped in the same
    transaction, so the result shows once. The caller checks *first_root* with
    ``require_first_root``, sets the verdict and commits.
    """
    section = TraceMetricsSection.CONVERSATION
    scope = _trace_scope(first_root)
    other_copies = [
        *scope,
        models.Trace.id != first_root.id,
        models.Trace.trace_metrics.has_key(section.value),
    ]
    values = _metrics_update_values(section, conversation_metrics, processed_at)
    ids = bulk_update(db, models.Trace, [models.Trace.id == first_root.id], values)
    bulk_update(
        db,
        models.Trace,
        other_copies,
        {"trace_metrics": without_metrics_key(models.Trace.trace_metrics, section)},
    )
    return len(ids)


def newest_trace_ids(
    db: Session,
    project_id: Any,
    limit: int,
    *,
    trace_ids: Optional[List[str]] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    environment: Optional[str] = None,
    test_run_id: Optional[Any] = None,
) -> Tuple[List[str], int]:
    """Ids of the project's traces with a root span, newest first by their latest root,
    and how many matched before ``limit``: among ``trace_ids`` when given (a moved turn's old
    id stands for its conversation), else those whose roots match the filters."""
    trace = models.Trace
    criteria = [trace.project_id == project_id, trace.parent_span_id.is_(None)]
    if trace_ids is not None:
        criteria.append(trace.trace_id.in_(set(current_trace_ids(db, trace_ids).values())))
    if since is not None:
        criteria.append(trace.start_time >= since)
    if until is not None:
        criteria.append(trace.start_time < until)
    if environment is not None:
        criteria.append(trace.environment == environment)
    if test_run_id is not None:
        criteria.append(trace.test_run_id == test_run_id)
    latest = func.max(trace.start_time)
    rows = db.execute(
        select(trace.trace_id, func.count().over())
        .where(*criteria)
        .group_by(trace.trace_id)
        .order_by(latest.desc(), trace.trace_id)
        .limit(limit)
    ).all()
    return [trace_id for trace_id, _ in rows], (rows[0][1] if rows else 0)


def root_span_counts(db: Session, project_id: Any, trace_ids: List[str]) -> Tuple[int, int]:
    """``(root spans, traces that are conversations)`` among ``trace_ids`` in one project."""
    if not trace_ids:
        return 0, 0
    trace = models.Trace
    conversations = func.count(func.distinct(trace.trace_id)).filter(
        trace.conversation_id.isnot(None)
    )
    roots, conversational = db.execute(
        select(func.count(trace.id), conversations).where(
            trace.project_id == project_id,
            trace.parent_span_id.is_(None),
            trace.trace_id.in_(trace_ids),
        )
    ).one()
    return roots, conversational


def root_span_rows(db: Session, project_id: Any, trace_id: str) -> List[models.Trace]:
    """The trace's root spans in one project, first root first (``start_time``, then id)."""
    return (
        db.query(models.Trace)
        .filter(
            models.Trace.project_id == project_id,
            models.Trace.trace_id == trace_id,
            models.Trace.parent_span_id.is_(None),
        )
        .order_by(asc(models.Trace.start_time), asc(models.Trace.id))
        .all()
    )


def recent_root_spans(
    db: Session, project_id: Any, trace_id: str, seconds: float
) -> List[models.Trace]:
    """The root spans in one project that arrived under a trace id and were stored in the
    last ``seconds``."""
    # Both times are the database's, so a caller whose clock is off still gets the right spans.
    stored_since = func.now() - timedelta(seconds=seconds)
    return (
        db.query(models.Trace)
        .filter(
            models.Trace.project_id == project_id,
            or_(models.Trace.trace_id == trace_id, models.Trace.source_trace_id == trace_id),
            models.Trace.parent_span_id.is_(None),
            models.Trace.created_at >= stored_since,
        )
        .all()
    )


def lock_span(db: Session, span_row_id: Any) -> Optional[models.Trace]:
    """The span row, reloaded and locked (``FOR UPDATE``) until the transaction ends.

    Evaluations and trace annotations that write the same span's results and verdict take
    this first, so each works from what the others committed rather than from what it read."""
    return (
        db.query(models.Trace)
        .filter(models.Trace.id == span_row_id)
        .with_for_update(of=models.Trace)
        .populate_existing()
        .one_or_none()
    )


def span_row_ids(
    db: Session,
    organization_id: Any,
    project_id: Any,
    trace_id: str,
    span_ids: Iterable[str],
) -> Dict[str, UUID]:
    """The row id of each of ``span_ids`` stored in ``trace_id`` in that org and project;
    missing spans are left out. A trace id is unique only within a project, so the same
    trace stored elsewhere never resolves."""
    wanted = sorted({span_id for span_id in span_ids if span_id})
    if not trace_id or not wanted or project_id is None:
        return {}
    rows = db.execute(
        select(models.Trace.id, models.Trace.span_id).where(
            models.Trace.organization_id == organization_id,
            models.Trace.project_id == project_id,
            models.Trace.trace_id == trace_id,
            models.Trace.span_id.in_(wanted),
        )
    ).all()
    return {span_id: row_id for row_id, span_id in rows}


def first_trace_id_of_test_result(db: Session, test_result_id: UUID) -> Optional[str]:
    """The trace a test result's first root span belongs to, if its spans are stored."""
    return db.execute(
        select(models.Trace.trace_id)
        .where(
            models.Trace.test_result_id == test_result_id,
            models.Trace.parent_span_id.is_(None),
        )
        .order_by(models.Trace.start_time)
        .limit(1)
    ).scalar_one_or_none()


def trace_ids_of_test_results(db: Session, test_result_ids: List[UUID]) -> Dict[UUID, str]:
    """Each test result's trace: the one its first root span belongs to."""
    if not test_result_ids:
        return {}
    rows = db.execute(
        select(models.Trace.test_result_id, models.Trace.trace_id)
        .where(
            models.Trace.test_result_id.in_(test_result_ids),
            models.Trace.parent_span_id.is_(None),
        )
        .distinct(models.Trace.test_result_id)
        .order_by(models.Trace.test_result_id, models.Trace.start_time)
    ).all()
    return {test_result_id: trace_id for test_result_id, trace_id in rows}


def get_trace_metrics_aggregated(
    db: Session,
    organization_id: str,
    project_id: str,
    environment: Optional[str] = None,
    start_time_after: Optional[datetime] = None,
    start_time_before: Optional[datetime] = None,
    test_run_id: Optional[str] = None,
) -> dict:
    """Compute trace metrics using SQL-level aggregation.

    Uses PostgreSQL aggregate functions (COUNT, SUM, AVG, percentile_cont)
    to avoid loading large result sets into Python memory.

    ``test_run_id`` narrows every metric to one run's traces. It is stamped on root
    spans only, so the scope takes every span of those traces: filtering span rows on
    it would drop the llm.invoke children that carry the tokens, leaving them at zero
    until enrichment copies its totals onto the root. Note that ``total_spans``
    counts span rows while the traces list shows one deduped root span per trace;
    ``total_traces`` is a distinct count of trace_id, so that one still lines up
    with the rows on screen.
    """
    from uuid import UUID

    from sqlalchemy import case
    from sqlalchemy.sql import functions as sqlfunc

    T = models.Trace

    filters = [
        T.organization_id == UUID(organization_id),
        T.project_id == UUID(project_id),
        T.deleted_at.is_(None),
    ]
    if environment:
        filters.append(T.environment == environment)
    if start_time_after:
        filters.append(T.start_time >= start_time_after)
    if start_time_before:
        filters.append(T.start_time <= start_time_before)
    test_run_uuid = validate_uuid_param(test_run_id, "test_run_id")
    if test_run_uuid:
        filters.append(run_trace_clause(UUID(organization_id), project_id, test_run_uuid))

    base = db.query(T).filter(*filters).subquery()

    # Tokens, costs and models come from the stored per-trace rows of the traces in scope,
    # in one statement, so the spans are only read for their narrow columns.
    TU = models.TraceUsage
    traces_in_scope = select(base.c.trace_id).distinct()
    token_cost_agg = (
        db.query(
            func.coalesce(func.sum(TU.total_tokens), 0).label("total_tokens"),
            func.coalesce(func.sum(TU.input_tokens), 0).label("total_input_tokens"),
            func.coalesce(func.sum(TU.output_tokens), 0).label("total_output_tokens"),
            func.coalesce(func.sum(func.coalesce(TU.total_cost_usd, 0)), 0).label("total_cost_usd"),
            func.coalesce(func.sum(TU.input_cost_usd), 0).label("total_input_cost_usd"),
            func.coalesce(func.sum(TU.output_cost_usd), 0).label("total_output_cost_usd"),
            # COUNT skips NULLs, so this is how many traces carry a cost figure at all --
            # which is what separates a scope that cost nothing from one nobody has priced.
            func.count(TU.total_cost_usd).label("priced_traces"),
            func.jsonb_agg(TU.models)
            .filter(func.jsonb_array_length(TU.models) > 0)
            .label("trace_models"),
        )
        .filter(TU.organization_id == UUID(organization_id), TU.trace_id.in_(traces_in_scope))
        .one()
    )

    # Percentiles need the whole scope sorted, so the span-type counts are their own,
    # cheaper statement: folded into one GROUPING SETS pass they cost more on 130k spans.
    agg = db.query(
        func.count(func.distinct(base.c.trace_id)).label("total_traces"),
        # Enrichment stamps processed_at on every span row of a trace it has finished,
        # so this says how much of the scope it still has to get through.
        func.count(func.distinct(case((base.c.processed_at.isnot(None), base.c.trace_id)))).label(
            "enriched_traces"
        ),
        func.count(base.c.id).label("total_spans"),
        func.count(case((base.c.status_code == "ERROR", 1))).label("error_count"),
        func.coalesce(func.avg(base.c.duration_ms), 0).label("avg_duration_ms"),
        func.coalesce(sqlfunc.percentile_cont(0.5).within_group(base.c.duration_ms), 0).label(
            "p50_duration_ms"
        ),
        func.coalesce(sqlfunc.percentile_cont(0.95).within_group(base.c.duration_ms), 0).label(
            "p95_duration_ms"
        ),
        func.coalesce(sqlfunc.percentile_cont(0.99).within_group(base.c.duration_ms), 0).label(
            "p99_duration_ms"
        ),
    ).one()
    op_rows = (
        db.query(base.c.span_type.label("op_type"), func.count(base.c.id).label("total_spans"))
        .group_by(base.c.span_type)
        .all()
    )

    total_spans = agg.total_spans or 0
    error_count = agg.error_count or 0

    # The provider is finished in Python, not SQL: a span that stamped none needs the
    # model-name lookup, which is a LiteLLM call. Ordered by model name because the rows
    # arrive in no defined order, and an API that reshuffles its own list between
    # identical calls makes the UI jump and the tests flaky. Providers follow that same
    # order rather than being sorted on their own, so index 0 of each still names one
    # model and the provider that served it.
    pairs = sorted(
        {
            (
                model_name,
                resolve_provider({AISpanAttributes.MODEL_PROVIDER: provider}, model_name),
            )
            for trace_models in token_cost_agg.trace_models or []
            for model_name, provider in trace_models
        }
    )
    models_used = list(dict.fromkeys(model for model, _ in pairs))
    providers_used = list(dict.fromkeys(provider for _, provider in pairs))

    return {
        "total_traces": agg.total_traces or 0,
        "enriched_traces": agg.enriched_traces or 0,
        "priced_traces": token_cost_agg.priced_traces or 0,
        "total_spans": total_spans,
        "total_tokens": int(token_cost_agg.total_tokens or 0),
        "total_input_tokens": int(token_cost_agg.total_input_tokens or 0),
        "total_output_tokens": int(token_cost_agg.total_output_tokens or 0),
        "total_cost_usd": round(float(token_cost_agg.total_cost_usd or 0), 6),
        "total_input_cost_usd": round(float(token_cost_agg.total_input_cost_usd or 0), 6),
        "total_output_cost_usd": round(float(token_cost_agg.total_output_cost_usd or 0), 6),
        "models_used": models_used,
        "providers_used": providers_used,
        "error_spans": error_count,
        "error_rate": round(error_count / total_spans, 4) if total_spans else 0,
        "avg_duration_ms": round(float(agg.avg_duration_ms or 0), 2),
        "p50_duration_ms": round(float(agg.p50_duration_ms or 0), 2),
        "p95_duration_ms": round(float(agg.p95_duration_ms or 0), 2),
        "p99_duration_ms": round(float(agg.p99_duration_ms or 0), 2),
        "operation_breakdown": {row.op_type: row.total_spans for row in op_rows},
    }


def get_spans_by_ids(db: Session, span_ids: List[UUID]) -> Dict[UUID, models.Trace]:
    """Span rows by their database id."""
    if not span_ids:
        return {}
    rows = db.query(models.Trace).filter(models.Trace.id.in_(span_ids)).all()
    return {row.id: row for row in rows}


def get_root_spans_for_traces(db: Session, trace_ids: List[str]) -> List[models.Trace]:
    """Every root span of the given OTEL traces, earliest first."""
    if not trace_ids:
        return []
    return (
        db.query(models.Trace)
        .filter(models.Trace.trace_id.in_(trace_ids), models.Trace.parent_span_id.is_(None))
        .order_by(models.Trace.start_time)
        .all()
    )


def expired_traces(db: Session, organization_id: str, project_id, cutoff: datetime):
    """Span rows of one project (``None``: no project) stored before *cutoff*, which the
    retention sweep deletes. A trace with a live annotation on any of its spans is kept whole.

    The ``organization_id`` filters keep ``bypass_tenant_filter`` callers in the org.
    """

    in_scope = and_(
        models.Trace.organization_id == str(organization_id),
        models.Trace.project_id.is_(None)
        if project_id is None
        else models.Trace.project_id == project_id,
    )
    annotated = (
        select(models.Trace.trace_id)
        .join(
            models.Annotation,
            and_(
                models.Annotation.entity_id == models.Trace.id,
                models.Annotation.entity_type == EntityType.TRACE.value,
                models.Annotation.deleted_at.is_(None),
            ),
        )
        .where(in_scope, models.Annotation.organization_id == str(organization_id))
    )
    return db.query(models.Trace).filter(
        in_scope,
        models.Trace.created_at < cutoff,
        models.Trace.trace_id.notin_(annotated),
    )


def count_traces_with_spans_before(
    db: Session, organization_id: str, project_id: Optional[str], cutoff: datetime
) -> int:
    """Distinct traces the retention sweep would delete at *cutoff*."""
    query = expired_traces(db, organization_id, project_id, cutoff)
    return query.with_entities(func.count(distinct(models.Trace.trace_id))).scalar() or 0
