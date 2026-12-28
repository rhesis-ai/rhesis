"""Write ``metric_result`` rows for stored results that have none.

Used by migration 8cce560cced1 for everything stored before the table existed, and by the
``reconcile_metric_results`` job for any job-path row write that failed, which leaves a
subject's JSONB without rows. It finds those subjects and writes them, so it is idempotent and
safe to run any number of times. A result stored without a target judged the turn, or the
conversation for a conversation's results.

Rows are what the write paths write: one ``metric`` row per entry carrying ``is_successful``
(the rule ``v_metric_stats`` used) and one ``unit`` row per entry of its ``spans`` array.

- Test results: from ``test_result.test_metrics``. The trace is the result's first root span.
- Production turns: from ``turn_metrics`` on the root spans that carry it.
- Production conversations: from ``conversation_metrics`` on the earliest root span holding
  them, anchored on the trace's first root. Every span may hold a copy, and only one is
  counted.

Tenant JSON is not trusted: every cast is guarded, so a malformed entry gives NULLs (or no
unit row) rather than an error that aborts the run. Subjects are found per project and
written a batch at a time, each batch one statement.
"""

import logging
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Callable, Dict, FrozenSet, Iterator, Optional

import sqlalchemy as sa

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

logger = logging.getLogger(__name__)

BATCH_SIZE = 500

# Say where the time is going this often. A run over many organizations is long enough that
# silence is indistinguishable from a hang, and the breakdown names the statement to fix.
PROGRESS_EVERY_SCOPES = 100

# A single scope over this is named on its own, so one heavy organization is not hidden by
# the periodic line, which a long scope would delay past the point of being useful.
SLOW_SCOPE_SECONDS = 10.0


class _Clock:
    """Cumulative seconds and call counts per statement, so a slow run names its hot spot."""

    def __init__(self) -> None:
        self.seconds: Dict[str, float] = {}
        self.calls: Dict[str, int] = {}
        self.started = time.monotonic()

    @contextmanager
    def time(self, step: str) -> Iterator[None]:
        at = time.monotonic()
        try:
            yield
        finally:
            self.seconds[step] = self.seconds.get(step, 0.0) + (time.monotonic() - at)
            self.calls[step] = self.calls.get(step, 0) + 1

    def summary(self) -> str:
        """Total elapsed, then the costliest statements. Time unaccounted for by any step is
        the scope walk itself: binding each scope's GUCs and listing its projects."""
        elapsed = time.monotonic() - self.started
        steps = sorted(self.seconds.items(), key=lambda item: -item[1])
        counted = sum(self.seconds.values())
        parts = [f"{name} {secs:.1f}s/{self.calls[name]}" for name, secs in steps[:6]]
        parts.append(f"scope walk {elapsed - counted:.1f}s")
        return f"{elapsed:.1f}s elapsed [" + ", ".join(parts) + "]"


_IN_SCOPE = """{alias}.organization_id = CAST(:org_id AS uuid)
      AND {alias}.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)"""


class _Kind:
    """One kind of subject: how to find the pending ones, and how to read them as rows."""

    def __init__(
        self, source: str, pending: str, subjects: str, conflict: str, key: str, target: str
    ):
        self.source = source
        self.target = target
        """The target of a stored result that names none."""
        self.pending = pending
        self.subjects = subjects
        self.conflict = conflict
        self.key = key
        """The pending subjects' id column, which they are ordered by."""


_TEST_CONFLICT = (
    "(organization_id, project_id, metric_name, test_result_id, unit_index) WHERE source = 'test'"
)
_TRACE_CONFLICT = (
    "(organization_id, project_id, metric_name, trace_id, subject_span_id, unit_index) "
    "WHERE source = 'trace'"
)

_TEST = _Kind(
    "test",
    target="turn",
    pending=f"""
    SELECT trs.id FROM test_result trs
    WHERE {_IN_SCOPE.format(alias="trs")}
      AND jsonb_typeof(trs.test_metrics -> 'metrics') = 'object'
      {{since:trs.created_at}}
      AND NOT EXISTS (
          SELECT 1 FROM metric_result r
          WHERE r.test_result_id = trs.id AND r.source = 'test')
""",
    subjects="""
    SELECT 'test' AS source, trs.organization_id, trs.project_id,
        trs.id AS test_result_id, trs.test_run_id,
        (SELECT t.trace_id FROM trace t
         WHERE t.test_result_id = trs.id AND t.organization_id = trs.organization_id
           AND t.parent_span_id IS NULL
         ORDER BY t.start_time, t.id LIMIT 1) AS trace_id,
        CAST(NULL AS varchar) AS subject_span_id, CAST(NULL AS uuid) AS span_row_id,
        CAST(NULL AS varchar) AS environment, trs.created_at AS occurred_at,
        trs.deleted_at, trs.test_metrics -> 'metrics' AS metrics
    FROM test_result trs
    WHERE trs.id = ANY(CAST(:ids AS uuid[]))
""",
    conflict=_TEST_CONFLICT,
    key="trs.id",
)

_TURN = _Kind(
    "trace",
    target="turn",
    pending=f"""
    SELECT s.id FROM trace s
    WHERE {_IN_SCOPE.format(alias="s")}
      AND s.parent_span_id IS NULL
      AND jsonb_typeof(s.trace_metrics #> '{{{{turn_metrics,metrics}}}}') = 'object'
      {{since:s.start_time}}
      AND NOT EXISTS (
          SELECT 1 FROM metric_result r
          WHERE r.project_id = s.project_id AND r.trace_id = s.trace_id
            AND r.source = 'trace' AND r.subject_span_id = s.span_id)
""",
    subjects="""
    SELECT 'trace' AS source, s.organization_id, s.project_id,
        CAST(NULL AS uuid) AS test_result_id, CAST(NULL AS uuid) AS test_run_id,
        s.trace_id, s.span_id AS subject_span_id, s.id AS span_row_id,
        s.environment, s.start_time AS occurred_at, s.deleted_at,
        s.trace_metrics #> '{turn_metrics,metrics}' AS metrics
    FROM trace s
    WHERE s.id = ANY(CAST(:ids AS uuid[]))
""",
    conflict=_TRACE_CONFLICT,
    key="s.id",
)

_CONVERSATION = _Kind(
    "trace",
    target="conversation",
    pending=f"""
    SELECT first.id FROM (
        SELECT DISTINCT ON (s.trace_id) s.id, s.project_id, s.trace_id
        FROM trace s
        WHERE {_IN_SCOPE.format(alias="s")}
          AND s.parent_span_id IS NULL
          AND jsonb_typeof(s.trace_metrics #> '{{{{conversation_metrics,metrics}}}}') = 'object'
          {{since:s.start_time}}
        ORDER BY s.trace_id, s.start_time, s.id
    ) first
    WHERE NOT EXISTS (
        SELECT 1 FROM metric_result r
        WHERE r.project_id = first.project_id AND r.trace_id = first.trace_id
          AND r.source = 'trace' AND r.subject_span_id IS NULL)
""",
    # Read from the earliest root holding the results, anchored on the trace's first root,
    # the conversation's one home, so the rows go with that span.
    subjects="""
    SELECT 'trace' AS source, s.organization_id, s.project_id,
        CAST(NULL AS uuid) AS test_result_id, CAST(NULL AS uuid) AS test_run_id,
        s.trace_id, CAST(NULL AS varchar) AS subject_span_id,
        COALESCE((
            SELECT f.id FROM trace f
            WHERE f.organization_id = s.organization_id
              AND f.project_id IS NOT DISTINCT FROM s.project_id
              AND f.trace_id = s.trace_id AND f.parent_span_id IS NULL
            ORDER BY f.start_time, f.id
            LIMIT 1
        ), s.id) AS span_row_id,
        s.environment, s.start_time AS occurred_at, s.deleted_at,
        s.trace_metrics #> '{conversation_metrics,metrics}' AS metrics
    FROM trace s
    WHERE s.id = ANY(CAST(:ids AS uuid[]))
""",
    conflict=_TRACE_CONFLICT,
    key="first.id",
)

KINDS = (_TEST, _TURN, _CONVERSATION)

_COLUMNS = """organization_id, project_id, source, level, metric_id, metric_name, target,
    test_result_id, test_run_id, trace_id, subject_span_id, span_row_id, unit_span_id,
    unit_index, span_kind, span_name, agent_name, is_successful, not_applicable, score,
    score_label, reason, measured, expected, automated_success, has_override, environment,
    occurred_at, deleted_at"""


def _bool(json_value: str) -> str:
    """A JSON value as a boolean when it is one (or the text "true"/"false"), else NULL."""
    return f"""CASE jsonb_typeof({json_value})
        WHEN 'boolean' THEN CAST({json_value} #>> '{{}}' AS boolean)
        WHEN 'string' THEN CASE lower({json_value} #>> '{{}}')
            WHEN 'true' THEN true WHEN 'false' THEN false END
        END"""


def _has_error(value: str) -> str:
    """Whether a JSON value is an error, as Python's truth test reads it."""
    falsy = "'null', '\"\"', 'false', '0', '[]', '{}'"
    return f"COALESCE({value} NOT IN ({falsy}), false)"


# A metric that errored stores a placeholder score and verdict. A reviewer's override moves the
# error inside itself, and its verdict then stands.
_OVERRIDDEN = """COALESCE(jsonb_typeof(m.entry -> 'override') = 'object'
             AND m.entry -> 'override' <> '{}'::jsonb, false)"""


def errored_sql(entry: str) -> str:
    """Whether a stored metric entry errored, as ``entry_error`` reads it."""
    return f"""({_has_error(f"{entry} -> 'error'")}
             OR {_has_error(f"{entry} #> '{{override,original_error}}'")})"""


_ERRORED = errored_sql("m.entry")


def _verdict(entry: str, errored: str = "false", overridden: str = "false") -> str:
    """is_successful .. expected, read from one stored entry (a metric or a unit)."""
    return f"""CASE WHEN jsonb_typeof({entry} -> 'is_successful') = 'boolean'
            AND ({overridden} OR NOT {errored})
            THEN CAST({entry} ->> 'is_successful' AS boolean) END,
        COALESCE({entry} -> 'not_applicable' = 'true'::jsonb, false),
        CASE WHEN jsonb_typeof({entry} -> 'score') = 'number' AND NOT {errored}
            THEN CAST({entry} ->> 'score' AS double precision) END,
        CASE WHEN jsonb_typeof({entry} -> 'score') = 'string' AND NOT {errored}
            THEN {entry} ->> 'score' END,
        left({entry} ->> 'reason', 4000),
        NULLIF({entry} -> 'measured', 'null'::jsonb),
        NULLIF({entry} -> 'expected', 'null'::jsonb)"""


# A turn is a unit's index when it is a whole number the column holds; otherwise its place.
_UNIT_INDEX = """CASE WHEN jsonb_typeof(u.value -> 'turn') = 'number'
            AND (u.value ->> 'turn') ~ '^[0-9]{1,5}$'
        THEN CASE WHEN CAST(u.value ->> 'turn' AS integer) <= 32767
            THEN CAST(u.value ->> 'turn' AS smallint) ELSE CAST(u.ord - 1 AS smallint) END
        ELSE CAST(u.ord - 1 AS smallint) END"""

# The subject's own trace wins; a unit's id only for a result whose trace isn't linked.
_UNIT_TRACE = """CASE WHEN m.trace_id IS NOT NULL OR m.source = 'trace' THEN m.trace_id
        WHEN length(u.value ->> 'trace_id') <= 32 THEN u.value ->> 'trace_id' END"""

_UNIT_SPAN = "CASE WHEN length(u.value ->> 'span_id') <= 16 THEN u.value ->> 'span_id' END"


def _citations(entry: str) -> str:
    """The entry's citations that read as spans: objects with a numeric index and text or
    null for the rest. NULL when none is left."""
    citations = f"{entry} -> 'relevant_spans'"
    text_or_null = " AND ".join(
        f"coalesce(jsonb_typeof(c -> '{key}'), 'null') IN ('string', 'null')"
        for key in ("span_id", "kind", "name")
    )
    return f"""CASE WHEN jsonb_typeof({citations}) = 'array' THEN (
        SELECT jsonb_agg(c ORDER BY n) FROM jsonb_array_elements({citations})
            WITH ORDINALITY AS cited(c, n)
        WHERE jsonb_typeof(c) = 'object' AND jsonb_typeof(c -> 'index') = 'number'
          AND {text_or_null}
    ) END"""


def _rows_sql(kind: _Kind, agent_path: bool, newer: FrozenSet[str] = frozenset()) -> str:
    path_agent = "sp.agent_path[array_upper(sp.agent_path, 1)]" if agent_path else "NULL"
    path_column = ", t.agent_path" if agent_path else ""
    target = f"COALESCE(m.entry ->> 'target', '{kind.target}')"
    columns, metric_newer, unit_newer = _COLUMNS, "", ""
    if "relevant_spans" in newer:
        columns += ", relevant_spans"
        metric_newer += f", {_citations('m.entry')}"
        unit_newer += f", {_citations('u.value')}"
    if "errored" in newer:
        columns += ", errored"
        metric_newer += f", {_ERRORED}"
        unit_newer += ", false"
    return f"""
WITH subjects AS ({kind.subjects}),
entries AS (
    SELECT s.*, e.key AS metric_name, e.value AS entry,
        (SELECT CASE WHEN count(*) = 1 THEN (array_agg(mt.id))[1] END
         FROM metric mt
         WHERE mt.name = e.key AND mt.organization_id = s.organization_id
           AND mt.deleted_at IS NULL) AS metric_id
    FROM subjects s
    CROSS JOIN LATERAL jsonb_each(s.metrics) AS e(key, value)
    WHERE jsonb_typeof(e.value) = 'object' AND e.value ? 'is_successful'
)
INSERT INTO metric_result ({columns})
SELECT m.organization_id, m.project_id, m.source, 'metric', m.metric_id, m.metric_name,
    {target}, m.test_result_id, m.test_run_id, m.trace_id, m.subject_span_id,
    m.span_row_id, NULL, NULL, NULL, NULL, NULL,
    {_verdict("m.entry", _ERRORED, _OVERRIDDEN)},
    CASE WHEN NOT {_ERRORED} THEN COALESCE({_bool("m.entry #> '{override,original_value}'")},
             {_bool("m.entry -> 'is_successful'")}) END,
    {_OVERRIDDEN},
    m.environment, m.occurred_at, m.deleted_at{metric_newer}
FROM entries m
UNION ALL
SELECT m.organization_id, m.project_id, m.source, 'unit', m.metric_id, m.metric_name,
    {target}, m.test_result_id, m.test_run_id, {_UNIT_TRACE},
    m.subject_span_id, COALESCE(sp.id, m.span_row_id), {_UNIT_SPAN}, {_UNIT_INDEX},
    COALESCE(u.value ->> 'kind', sp.span_type), u.value ->> 'name',
    COALESCE(NULLIF(u.value ->> 'agent', ''), {path_agent}),
    {_verdict("u.value")},
    NULL, false, m.environment, m.occurred_at, m.deleted_at{unit_newer}
FROM entries m
CROSS JOIN LATERAL jsonb_array_elements(
    CASE WHEN jsonb_typeof(m.entry -> 'spans') = 'array' THEN m.entry -> 'spans'
         ELSE '[]'::jsonb END
) WITH ORDINALITY AS u(value, ord)
LEFT JOIN LATERAL (
    SELECT t.id, t.span_type{path_column} FROM trace t
    WHERE t.organization_id = m.organization_id
      AND t.project_id IS NOT DISTINCT FROM m.project_id
      AND t.trace_id = {_UNIT_TRACE} AND t.span_id = {_UNIT_SPAN}
    ORDER BY t.start_time, t.id
    LIMIT 1
) sp ON true
WHERE jsonb_typeof(u.value) = 'object' AND u.ord <= 32767
ON CONFLICT {kind.conflict} DO NOTHING
"""


def _pending_sql(kind: _Kind, since: Optional[datetime]) -> str:
    def condition(column: str) -> str:
        return f"AND {column} >= CAST(:since AS timestamptz)" if since else ""

    sql = kind.pending
    for column in ("trs.created_at", "s.start_time"):
        sql = sql.replace(f"{{since:{column}}}", condition(column))
    sql = sql.replace("{{", "{").replace("}}", "}")
    # Every pending id for the scope, in one statement. Paging this with a cursor read the
    # whole scope back for each page: the filter has no index to seek on, so each page cost
    # a full scan and sort of the scope rather than the batch it returned.
    return f"{sql} ORDER BY {kind.key}"


def _has_agent_path(conn) -> bool:
    return "agent_path" in {c["name"] for c in sa.inspect(conn).get_columns("trace")}


# Rows of a test result written before its spans were linked to it have no trace. Once a
# root span names the result, its trace is theirs (the first root's, as at write time).
_FILL_TRACES = f"""
WITH waiting AS (
    SELECT DISTINCT r.test_result_id FROM metric_result r
    WHERE {_IN_SCOPE.format(alias="r")}
      AND r.source = 'test' AND r.trace_id IS NULL AND r.test_result_id IS NOT NULL
      {{since:r.occurred_at}}
), linked AS (
    SELECT DISTINCT ON (t.test_result_id) t.test_result_id, t.trace_id
    FROM trace t JOIN waiting w ON w.test_result_id = t.test_result_id
    WHERE {_IN_SCOPE.format(alias="t")} AND t.parent_span_id IS NULL
    ORDER BY t.test_result_id, t.start_time, t.id
)
UPDATE metric_result r SET trace_id = linked.trace_id
FROM linked
WHERE r.test_result_id = linked.test_result_id
  AND {_IN_SCOPE.format(alias="r")}
  AND r.source = 'test' AND r.trace_id IS NULL
"""

# Units that know their trace and span id but not the span row, within the same project.
_FILL_SPANS = f"""
UPDATE metric_result r SET span_row_id = t.id
FROM trace t
WHERE {_IN_SCOPE.format(alias="r")}
  AND r.source = 'test' AND r.level = 'unit'
  AND r.span_row_id IS NULL AND r.trace_id IS NOT NULL AND r.unit_span_id IS NOT NULL
  {{since:r.occurred_at}}
  AND t.organization_id = r.organization_id AND t.project_id = r.project_id
  AND t.trace_id = r.trace_id AND t.span_id = r.unit_span_id
"""


def _with_since(sql: str, since: Optional[datetime]) -> str:
    condition = "AND r.occurred_at >= CAST(:since AS timestamptz)" if since else ""
    return sql.replace("{since:r.occurred_at}", condition)


# Columns added after migration 8cce560cced1, which runs this before they exist.
_NEWER_COLUMNS = frozenset({"relevant_spans", "errored"})


def _newer_columns(conn) -> FrozenSet[str]:
    columns = sa.inspect(conn).get_columns("metric_result")
    return _NEWER_COLUMNS & {c["name"] for c in columns}


def backfill_scope(
    conn,
    org_id: str,
    project_id: Optional[str],
    since: Optional[datetime] = None,
    batch_size: int = BATCH_SIZE,
    agent_path: Optional[bool] = None,
    newer: Optional[FrozenSet[str]] = None,
    clock: Optional["_Clock"] = None,
) -> int:
    """Write rows for one tenant scope's subjects that have none, ``since`` a time if given,
    a batch of subjects at a time. Then give test rows written before their spans were linked
    the trace and span rows those spans now provide. Returns the rows written or filled.

    The scope's pending ids are read once and held, rather than paged: the filter has no
    index to seek on, so a cursor made every page re-scan the whole scope. One scope's ids
    are small next to the rows they describe.

    ``metric_result`` forces RLS, so ``app.current_organization`` and ``app.current_project``
    must name this scope on ``conn``'s transaction. ``backfill`` binds them through
    ``iter_tenant_scopes`` before each scope, for the migration and the reconcile job alike."""
    if agent_path is None:
        agent_path = _has_agent_path(conn)
    if newer is None:
        newer = _newer_columns(conn)
    if clock is None:
        clock = _Clock()
    scope = {"org_id": org_id, "project_id": project_id}
    if since is not None:
        scope["since"] = since
    written = 0
    for kind in KINDS:
        pending = sa.text(_pending_sql(kind, since))
        rows = sa.text(_rows_sql(kind, agent_path, newer))
        subject = f"{kind.source}/{kind.target}"
        with clock.time(f"find {subject}"):
            ids = [str(row[0]) for row in conn.execute(pending, scope)]
        for start in range(0, len(ids), batch_size):
            with clock.time(f"write {subject}"):
                written += conn.execute(rows, {"ids": ids[start : start + batch_size]}).rowcount
    for name, fill in (("fill traces", _FILL_TRACES), ("fill spans", _FILL_SPANS)):
        with clock.time(name):
            written += conn.execute(sa.text(_with_since(fill, since)), scope).rowcount
    return written


def backfill(
    conn,
    since: Optional[datetime] = None,
    batch_size: int = BATCH_SIZE,
    after_scope: Optional[Callable[[], None]] = None,
) -> int:
    """``backfill_scope`` over every organization and project. ``iter_tenant_scopes`` binds
    each scope's GUCs (transaction-local) before yielding it, so a caller that commits in
    ``after_scope`` gets them bound again for the next scope. Returns the rows written."""
    agent_path, newer = _has_agent_path(conn), _newer_columns(conn)
    clock = _Clock()
    written = scopes = 0
    for org_id, project_id in iter_tenant_scopes(conn):
        at = time.monotonic()
        written += backfill_scope(
            conn, org_id, project_id, since, batch_size, agent_path, newer, clock
        )
        took = time.monotonic() - at
        scopes += 1
        if took >= SLOW_SCOPE_SECONDS:
            logger.info("backfill: scope org=%s project=%s took %.1fs", org_id, project_id, took)
        if scopes % PROGRESS_EVERY_SCOPES == 0:
            logger.info("backfill: %d scopes, %d rows, %s", scopes, written, clock.summary())
        if after_scope is not None:
            after_scope()
    logger.info("backfill finished: %d scopes, %d rows, %s", scopes, written, clock.summary())
    return written
