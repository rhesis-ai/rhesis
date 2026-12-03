"""Make metric_result the one store of verdicts

``test_result.test_metrics`` and ``trace.trace_metrics`` held every verdict beside the rows.
This moves what only the JSONB held onto the rows, gives the rows one key, and drops both
columns. Each result also gets ``test_spec``, the test as it ran.

1. Rows for any stored result that has none (a write the hourly job hadn't caught yet).
2. ``details`` (the rest of an entry: backend, threshold, error, a metric's own keys),
   ``override`` (who overrode a verdict) and the full ``reason`` (rows kept 4000
   characters), copied from the JSONB.
3. One key, ``(organization, project, metric, run, trace, subject span, unit, test
   result)``, ``NULLS NOT DISTINCT``. The metric is its id, else its name. ``metric_id`` loses
   its foreign key: a test's own metrics have ids but no ``metric`` row.
4. ``test_spec`` from each result's test as it stands now.
5. ``v_test_result_stats`` loses its ``test_metrics`` column; both JSONB columns go.

Data steps run once per tenant scope, as ``metric_result`` forces RLS. Reviewers' turn
verdicts on traces (``turn_overrides``) are not copied: their annotations hold them.

Revision ID: 3e6b1c9d4f20
Revises: c3d9e1f7a2b4
Create Date: 2026-12-03
"""

import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from rhesis.backend.alembic.utils.metric_result_backfill import backfill
from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "3e6b1c9d4f20"
down_revision: Union[str, None] = "c3d9e1f7a2b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "metric_result"
METRIC_KEY = "COALESCE(metric_id, md5('metric:' || metric_name)::uuid)"
KEY_COLUMNS = (
    f"organization_id, project_id, ({METRIC_KEY}), test_run_id, trace_id, subject_span_id, "
    "unit_index, test_result_id"
)

_IN_SCOPE = """{alias}.organization_id = CAST(:org_id AS uuid)
    AND {alias}.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)"""

_ENTRY_COLUMNS = (
    "ARRAY['is_successful', 'not_applicable', 'score', 'reason', 'target', 'metric_id', "
    "'measured', 'expected', 'relevant_spans', 'spans', 'override']"
)
# The id the evaluator stamped on an entry, which rows backfilled by name may lack.
_STAMPED_ID = """COALESCE(r.metric_id, CASE WHEN (e.value ->> 'metric_id')
    ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
    THEN CAST(e.value ->> 'metric_id' AS uuid) END)"""
_UNIT_COLUMNS = (
    "ARRAY['is_successful', 'score', 'reason', 'measured', 'expected', 'relevant_spans']"
)

# As migration 8cce560cced1 indexed units: a valid turn, else the unit's place.
_UNIT_INDEX = """CASE WHEN jsonb_typeof(u.value -> 'turn') = 'number'
        AND (u.value ->> 'turn') ~ '^[0-9]{1,5}$'
        AND CAST(u.value ->> 'turn' AS integer) <= 32767
    THEN CAST(u.value ->> 'turn' AS smallint) ELSE CAST(u.ord - 1 AS smallint) END"""

# Each kind of subject: its stored metrics dict, and how its rows are found.
_TEST_SUBJECTS = f"""
    SELECT trs.id AS test_result_id, NULL::varchar AS trace_id, NULL::varchar AS span_id,
        trs.test_metrics -> 'metrics' AS metrics
    FROM test_result trs
    WHERE {_IN_SCOPE.format(alias="trs")}
      AND jsonb_typeof(trs.test_metrics -> 'metrics') = 'object'"""
_TEST_MATCH = "r.test_result_id = s.test_result_id"

_TURN_SUBJECTS = f"""
    SELECT NULL::uuid AS test_result_id, t.trace_id, t.span_id,
        t.trace_metrics #> '{{turn_metrics,metrics}}' AS metrics
    FROM trace t
    WHERE {_IN_SCOPE.format(alias="t")} AND t.parent_span_id IS NULL
      AND jsonb_typeof(t.trace_metrics #> '{{turn_metrics,metrics}}') = 'object'"""
_CONVERSATION_SUBJECTS = f"""
    SELECT DISTINCT ON (t.trace_id) NULL::uuid AS test_result_id, t.trace_id,
        NULL::varchar AS span_id, t.trace_metrics #> '{{conversation_metrics,metrics}}' AS metrics
    FROM trace t
    WHERE {_IN_SCOPE.format(alias="t")} AND t.parent_span_id IS NULL
      AND jsonb_typeof(t.trace_metrics #> '{{conversation_metrics,metrics}}') = 'object'
    ORDER BY t.trace_id, t.start_time, t.id"""
_TRACE_MATCH = """r.test_result_id IS NULL AND r.test_run_id IS NULL
    AND r.trace_id = s.trace_id AND r.subject_span_id IS NOT DISTINCT FROM s.span_id"""

SUBJECTS = (
    (_TEST_SUBJECTS, _TEST_MATCH),
    (_TURN_SUBJECTS, _TRACE_MATCH),
    (_CONVERSATION_SUBJECTS, _TRACE_MATCH),
)


def _metric_sql(subjects: str, match: str) -> str:
    return f"""
WITH s AS ({subjects})
UPDATE {TABLE} r SET
    metric_id = {_STAMPED_ID},
    details = NULLIF(e.value - {_ENTRY_COLUMNS}, '{{}}'::jsonb),
    override = CASE WHEN jsonb_typeof(e.value -> 'override') = 'object'
        AND e.value -> 'override' <> '{{}}'::jsonb THEN e.value -> 'override' END,
    reason = NULLIF(e.value ->> 'reason', '')
FROM s CROSS JOIN LATERAL jsonb_each(s.metrics) AS e(key, value)
WHERE {_IN_SCOPE.format(alias="r")} AND {match}
  AND r.level = 'metric' AND r.metric_name = e.key AND jsonb_typeof(e.value) = 'object'
"""


def _unit_sql(subjects: str, match: str) -> str:
    return f"""
WITH s AS ({subjects})
UPDATE {TABLE} r SET
    metric_id = {_STAMPED_ID},
    details = NULLIF(u.value - {_UNIT_COLUMNS}, '{{}}'::jsonb),
    reason = NULLIF(u.value ->> 'reason', '')
FROM s CROSS JOIN LATERAL jsonb_each(s.metrics) AS e(key, value)
CROSS JOIN LATERAL jsonb_array_elements(
    CASE WHEN jsonb_typeof(e.value -> 'spans') = 'array' THEN e.value -> 'spans'
         ELSE '[]'::jsonb END
) WITH ORDINALITY AS u(value, ord)
WHERE {_IN_SCOPE.format(alias="r")} AND {match}
  AND r.level = 'unit' AND r.metric_name = e.key AND jsonb_typeof(u.value) = 'object'
  AND u.ord <= 32767 AND r.unit_index = {_UNIT_INDEX}
"""


# Rows the new key would hold twice (one metric under two names on one subject): keep one.
_DEDUPE = f"""
DELETE FROM {TABLE} r USING (
    SELECT id, row_number() OVER (
        PARTITION BY {KEY_COLUMNS} ORDER BY occurred_at, id
    ) AS n
    FROM {TABLE}
    WHERE {_IN_SCOPE.format(alias=TABLE)}
) d
WHERE r.id = d.id AND d.n > 1
"""

# The test as it ran, read from today's test: a goal makes it a simulation, else its prompt
# is its one turn. Built as TestSpec dumps it, with absent values left out.
_TEST_SPEC = f"""
UPDATE test_result trs SET test_spec = CASE
    WHEN tl.type_value = 'Multi-Turn' THEN CASE
        WHEN NULLIF(btrim(t.test_configuration ->> 'goal'), '') IS NOT NULL THEN
        jsonb_build_object(
            'turns', '[]'::jsonb,
            'simulation', jsonb_strip_nulls(jsonb_build_object(
                'instructions', NULLIF(btrim(t.test_configuration ->> 'instructions'), ''),
                'scenario', NULLIF(btrim(t.test_configuration ->> 'scenario'), ''),
                'min_turns', t.test_configuration -> 'min_turns',
                'max_turns', COALESCE(
                    NULLIF(t.test_configuration -> 'max_turns', 'null'::jsonb), '10'::jsonb)
            )),
            'expect', jsonb_strip_nulls(jsonb_build_object(
                'goal', btrim(t.test_configuration ->> 'goal'),
                'restrictions', NULLIF(btrim(t.test_configuration ->> 'restrictions'), ''),
                'tool_calls', t.test_configuration -> 'expected_tool_calls',
                'contract', CASE WHEN jsonb_typeof(t.test_metadata -> 'evaluation_contract')
                    = 'object' THEN t.test_metadata -> 'evaluation_contract' END
            )),
            'metrics', '[]'::jsonb)
        END
    WHEN NULLIF(btrim(p.content), '') IS NOT NULL THEN jsonb_build_object(
        'turns', jsonb_build_array(jsonb_build_object(
            'input', btrim(p.content),
            'files', '[]'::jsonb,
            'expect', jsonb_strip_nulls(jsonb_build_object(
                'response', NULLIF(btrim(p.expected_response), ''),
                'tool_calls', CASE WHEN jsonb_typeof(t.test_configuration) = 'object'
                    THEN t.test_configuration -> 'expected_tool_calls' END
            ))
        )),
        'expect', '{{}}'::jsonb,
        'metrics', '[]'::jsonb)
    END
FROM test t
LEFT JOIN type_lookup tl ON tl.id = t.test_type_id
LEFT JOIN prompt p ON p.id = t.prompt_id
WHERE {_IN_SCOPE.format(alias="trs")} AND t.id = trs.test_id AND trs.test_spec IS NULL
"""

_VIEW = "v_test_result_stats"


def _scoped(conn, statements) -> None:
    for org_id, project_id in iter_tenant_scopes(conn):
        scope = {"org_id": org_id, "project_id": project_id}
        for statement in statements:
            conn.execute(sa.text(statement), scope)


def _rewrite_view(conn, pattern: str, replacement: str) -> None:
    """Recreate the view from its current definition with ``pattern`` replaced once, so a
    definition changed by another migration is kept, and so are its grants."""
    definition = conn.execute(sa.text(f"SELECT pg_get_viewdef('{_VIEW}'::regclass, true)")).scalar()
    rewritten, changed = re.subn(pattern, replacement, definition, count=1, flags=re.M)
    if changed != 1:
        raise RuntimeError(f"{_VIEW}: no match for {pattern!r}")
    grantees = conn.execute(
        sa.text(
            "SELECT grantee FROM information_schema.role_table_grants"
            " WHERE table_schema = 'public' AND table_name = :view"
            " AND privilege_type = 'SELECT' AND grantee <> CURRENT_USER"
        ),
        {"view": _VIEW},
    ).scalars()
    targets = ["PUBLIC" if g == "PUBLIC" else f'"{g}"' for g in grantees]
    op.execute(f"DROP VIEW {_VIEW}")
    op.execute(f"CREATE VIEW {_VIEW} WITH (security_invoker = true) AS {rewritten}")
    for target in targets:
        op.execute(f"GRANT SELECT ON {_VIEW} TO {target}")


def upgrade() -> None:
    conn = op.get_bind()
    backfill(conn)

    op.add_column(TABLE, sa.Column("details", JSONB(), nullable=True))
    op.add_column(TABLE, sa.Column("override", JSONB(), nullable=True))
    op.add_column("test_result", sa.Column("test_spec", JSONB(), nullable=True))
    # Dropped first: stamped ids may name a metric deleted since.
    op.drop_constraint("metric_result_metric_id_fkey", TABLE, type_="foreignkey")

    copies = [
        sql(subjects, match) for subjects, match in SUBJECTS for sql in (_metric_sql, _unit_sql)
    ]
    _scoped(conn, [*copies, _DEDUPE, _TEST_SPEC])

    op.execute("DROP INDEX IF EXISTS uq_metric_result_test")
    op.execute("DROP INDEX IF EXISTS uq_metric_result_trace")
    op.execute(
        f"CREATE UNIQUE INDEX uq_metric_result_key ON {TABLE} ({KEY_COLUMNS}) NULLS NOT DISTINCT"
    )

    _rewrite_view(conn, r"^\s*\w+\.test_metrics,\s*\n", "")
    op.drop_column("test_result", "test_metrics")
    op.drop_column("trace", "trace_metrics")


# Each result's rows as the dict the JSONB held: combined rows with their units as spans.
_TEST_METRICS_BACK = f"""
UPDATE test_result trs SET test_metrics = jsonb_build_object('metrics', (
    SELECT jsonb_object_agg(m.metric_name, COALESCE(m.details, '{{}}'::jsonb)
        || jsonb_strip_nulls(jsonb_build_object(
            'is_successful', m.is_successful, 'score', COALESCE(to_jsonb(m.score),
            to_jsonb(m.score_label)), 'reason', m.reason, 'target', m.target,
            'metric_id', m.metric_id, 'measured', m.measured, 'expected', m.expected,
            'override', m.override, 'not_applicable', CASE WHEN m.not_applicable THEN true END,
            'spans', (SELECT jsonb_agg(COALESCE(u.details, '{{}}'::jsonb)
                || jsonb_strip_nulls(jsonb_build_object('is_successful', u.is_successful,
                    'score', u.score, 'reason', u.reason)) ORDER BY u.unit_index)
                FROM {TABLE} u WHERE u.test_result_id = m.test_result_id AND u.level = 'unit'
                  AND u.metric_name = m.metric_name))))
    FROM {TABLE} m WHERE m.test_result_id = trs.id AND m.level = 'metric'))
WHERE {_IN_SCOPE.format(alias="trs")}
  AND EXISTS (SELECT 1 FROM {TABLE} r WHERE r.test_result_id = trs.id)
"""


# Same-named metrics on one subject, which the old name-keyed indexes can't hold: the second
# and later take a number after the name, units with their metric.
_NUMBER_SHARED_NAMES = f"""
UPDATE {TABLE} r SET metric_name = r.metric_name || ' (' || d.n || ')'
FROM (
    SELECT id, dense_rank() OVER (
        PARTITION BY organization_id, project_id, metric_name, test_result_id, trace_id,
            subject_span_id
        ORDER BY {METRIC_KEY}
    ) AS n
    FROM {TABLE}
    WHERE {_IN_SCOPE.format(alias=TABLE)}
) d
WHERE r.id = d.id AND d.n > 1
"""


# Ids with no metric row (a test's own metrics) can't stay under the foreign key.
_UNKNOWN_METRICS = f"""
UPDATE {TABLE} r SET metric_id = NULL
WHERE {_IN_SCOPE.format(alias="r")} AND r.metric_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM metric m WHERE m.id = r.metric_id)
"""


def downgrade() -> None:
    # Test results get their verdicts back. Production results stay rows only: the previous
    # release's trace view reads the JSONB, so it shows them again once they're re-scored.
    conn = op.get_bind()
    op.add_column("trace", sa.Column("trace_metrics", JSONB(), nullable=True))
    op.add_column("test_result", sa.Column("test_metrics", JSONB(), nullable=True))
    _scoped(conn, [_NUMBER_SHARED_NAMES, _TEST_METRICS_BACK, _UNKNOWN_METRICS])

    _rewrite_view(conn, r"^(\s*)(\w+)\.test_id,\s*\n", r"\1\2.test_id,\n\1\2.test_metrics,\n")

    op.execute("DROP INDEX IF EXISTS uq_metric_result_key")
    op.execute(
        f"CREATE UNIQUE INDEX uq_metric_result_test ON {TABLE} "
        "(organization_id, project_id, metric_name, test_result_id, unit_index) "
        "NULLS NOT DISTINCT WHERE source = 'test'"
    )
    op.execute(
        f"CREATE UNIQUE INDEX uq_metric_result_trace ON {TABLE} "
        "(organization_id, project_id, metric_name, trace_id, subject_span_id, unit_index) "
        "NULLS NOT DISTINCT WHERE source = 'trace'"
    )
    op.create_foreign_key(
        "metric_result_metric_id_fkey", TABLE, "metric", ["metric_id"], ["id"], ondelete="SET NULL"
    )
    op.drop_column("test_result", "test_spec")
    op.drop_column(TABLE, "override")
    op.drop_column(TABLE, "details")
