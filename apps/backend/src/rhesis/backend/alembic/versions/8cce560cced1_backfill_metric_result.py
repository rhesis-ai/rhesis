"""Backfill metric_result from test_metrics and trace_metrics

Every stored metric result becomes rows, as the write paths now write them: one ``metric`` row
per entry carrying ``is_successful`` (the rule ``v_metric_stats`` used) and one ``unit`` row per
entry of its ``spans`` array.

- Test results: from ``test_result.test_metrics``. The trace is the result's first root span.
- Production turns: from ``turn_metrics`` on the root spans that carry it.
- Production conversations: from ``conversation_metrics`` on the first root span of each trace
  only. Every span holds a copy, and only one is counted.

``span_kind`` and ``agent_name`` fall back to the judged span when it is still stored;
``agent_name`` reads ``trace.agent_path`` when that column exists. A result outside any project
gives rows outside any project, as it is. A subject that already has rows is skipped, so a rerun
writes nothing twice. Soft-deleted results and spans give soft-deleted rows.

Walks every project of every organization (``iter_tenant_scopes``), one statement per subject
kind and project.

Revision ID: 8cce560cced1
Revises: ca5d566349e8
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "8cce560cced1"
down_revision: Union[str, None] = "ca5d566349e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IN_SCOPE = """{alias}.organization_id = CAST(:org_id AS uuid)
      AND {alias}.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)"""

# Each yields one row per evaluated subject, with the same columns.
_TEST_SUBJECTS = f"""
    SELECT 'test' AS source, trs.organization_id, trs.project_id,
        trs.id AS test_result_id, trs.test_run_id,
        (SELECT t.trace_id FROM trace t
         WHERE t.test_result_id = trs.id AND t.parent_span_id IS NULL
         ORDER BY t.start_time LIMIT 1) AS trace_id,
        CAST(NULL AS varchar) AS subject_span_id, CAST(NULL AS uuid) AS span_row_id,
        CAST(NULL AS varchar) AS environment, trs.created_at AS occurred_at,
        trs.deleted_at, trs.test_metrics -> 'metrics' AS metrics
    FROM test_result trs
    WHERE {_IN_SCOPE.format(alias="trs")}
      AND jsonb_typeof(trs.test_metrics -> 'metrics') = 'object'
      AND NOT EXISTS (
          SELECT 1 FROM metric_result r
          WHERE r.source = 'test' AND r.test_result_id = trs.id)
"""

_TURN_SUBJECTS = f"""
    SELECT 'trace' AS source, s.organization_id, s.project_id,
        CAST(NULL AS uuid) AS test_result_id, CAST(NULL AS uuid) AS test_run_id,
        s.trace_id, s.span_id AS subject_span_id, s.id AS span_row_id,
        s.environment, s.start_time AS occurred_at, s.deleted_at,
        s.trace_metrics #> '{{turn_metrics,metrics}}' AS metrics
    FROM trace s
    WHERE {_IN_SCOPE.format(alias="s")}
      AND s.parent_span_id IS NULL
      AND jsonb_typeof(s.trace_metrics #> '{{turn_metrics,metrics}}') = 'object'
      AND NOT EXISTS (
          SELECT 1 FROM metric_result r
          WHERE r.source = 'trace' AND r.project_id = s.project_id
            AND r.trace_id = s.trace_id AND r.subject_span_id = s.span_id)
"""

_CONVERSATION_SUBJECTS = f"""
    SELECT DISTINCT ON (s.trace_id) 'trace' AS source, s.organization_id, s.project_id,
        CAST(NULL AS uuid) AS test_result_id, CAST(NULL AS uuid) AS test_run_id,
        s.trace_id, CAST(NULL AS varchar) AS subject_span_id, s.id AS span_row_id,
        s.environment, s.start_time AS occurred_at, s.deleted_at,
        s.trace_metrics #> '{{conversation_metrics,metrics}}' AS metrics
    FROM trace s
    WHERE {_IN_SCOPE.format(alias="s")}
      AND s.parent_span_id IS NULL
      AND jsonb_typeof(s.trace_metrics #> '{{conversation_metrics,metrics}}') = 'object'
      AND NOT EXISTS (
          SELECT 1 FROM metric_result r
          WHERE r.source = 'trace' AND r.project_id = s.project_id
            AND r.trace_id = s.trace_id AND r.subject_span_id IS NULL)
    ORDER BY s.trace_id, s.start_time, s.id
"""

_SUBJECTS = (_TEST_SUBJECTS, _TURN_SUBJECTS, _CONVERSATION_SUBJECTS)

_COLUMNS = """organization_id, project_id, source, level, metric_id, metric_name, target,
    test_result_id, test_run_id, trace_id, subject_span_id, span_row_id, unit_span_id,
    unit_index, span_kind, span_name, agent_name, is_successful, not_applicable, score,
    score_label, reason, measured, expected, automated_success, has_override, environment,
    occurred_at, deleted_at"""


def _verdict(entry: str) -> str:
    """is_successful .. expected, read from one stored entry (a metric or a unit)."""
    return f"""CAST({entry} ->> 'is_successful' AS boolean),
        COALESCE({entry} -> 'not_applicable' = 'true'::jsonb, false),
        CASE WHEN jsonb_typeof({entry} -> 'score') = 'number'
            THEN CAST({entry} ->> 'score' AS double precision) END,
        CASE WHEN jsonb_typeof({entry} -> 'score') = 'string' THEN {entry} ->> 'score' END,
        left({entry} ->> 'reason', 4000),
        NULLIF({entry} -> 'measured', 'null'::jsonb),
        NULLIF({entry} -> 'expected', 'null'::jsonb)"""


def _rows_sql(subjects: str, agent_path: bool) -> str:
    path_agent = "sp.agent_path[array_upper(sp.agent_path, 1)]" if agent_path else "NULL"
    path_column = ", sp.agent_path" if agent_path else ""
    unit_trace = (
        "CASE WHEN m.source = 'trace' THEN m.trace_id "
        "ELSE COALESCE(u.value ->> 'trace_id', m.trace_id) END"
    )
    unit_span = "CASE WHEN length(u.value ->> 'span_id') <= 16 THEN u.value ->> 'span_id' END"
    return f"""
WITH subjects AS ({subjects}),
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
INSERT INTO metric_result ({_COLUMNS})
SELECT m.organization_id, m.project_id, m.source, 'metric', m.metric_id, m.metric_name,
    m.entry ->> 'target', m.test_result_id, m.test_run_id, m.trace_id, m.subject_span_id,
    m.span_row_id, NULL, NULL, NULL, NULL, NULL,
    {_verdict("m.entry")},
    COALESCE(CAST(m.entry #>> '{{override,original_value}}' AS boolean),
             CAST(m.entry ->> 'is_successful' AS boolean)),
    COALESCE(m.entry ? 'override' AND m.entry -> 'override' <> 'null'::jsonb
             AND m.entry -> 'override' <> '{{}}'::jsonb, false),
    m.environment, m.occurred_at, m.deleted_at
FROM entries m
UNION ALL
SELECT m.organization_id, m.project_id, m.source, 'unit', m.metric_id, m.metric_name,
    m.entry ->> 'target', m.test_result_id, m.test_run_id, {unit_trace},
    m.subject_span_id, COALESCE(sp.id, m.span_row_id), {unit_span},
    CASE WHEN jsonb_typeof(u.value -> 'turn') = 'number'
        THEN CAST(u.value ->> 'turn' AS smallint) ELSE CAST(u.ord - 1 AS smallint) END,
    COALESCE(u.value ->> 'kind', sp.span_type), u.value ->> 'name',
    COALESCE(u.value ->> 'agent', {path_agent}),
    {_verdict("u.value")},
    NULL, false, m.environment, m.occurred_at, m.deleted_at
FROM entries m
CROSS JOIN LATERAL jsonb_array_elements(
    CASE WHEN jsonb_typeof(m.entry -> 'spans') = 'array' THEN m.entry -> 'spans'
         ELSE '[]'::jsonb END
) WITH ORDINALITY AS u(value, ord)
LEFT JOIN LATERAL (
    SELECT t.id, t.span_type{path_column} FROM trace t
    WHERE t.trace_id = {unit_trace} AND t.span_id = {unit_span}
    LIMIT 1
) sp ON true
WHERE jsonb_typeof(u.value) = 'object'
ON CONFLICT DO NOTHING
"""


def _has_agent_path(conn) -> bool:
    return "agent_path" in {c["name"] for c in sa.inspect(conn).get_columns("trace")}


def upgrade() -> None:
    conn = op.get_bind()
    statements = [sa.text(_rows_sql(s, _has_agent_path(conn))) for s in _SUBJECTS]
    for org_id, project_id in iter_tenant_scopes(conn):
        for statement in statements:
            conn.execute(statement, {"org_id": org_id, "project_id": project_id})


def downgrade() -> None:
    # The rows are derived from the JSONB, which stays; the table's own downgrade drops them.
    pass
