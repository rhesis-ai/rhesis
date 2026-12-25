"""Store each trace's enrichment once, on its trace_usage row

Ingest wrote the trace's enrichment (cost breakdown, anomalies, metadata) onto every span
row of the trace, and rewrote every stored span whenever another batch of the trace
arrived. The blob grows with the trace's model calls, so a long agent run stored it
hundreds of times. It now lives once per trace, on trace_usage. This moves the newest copy
of each trace's blob there and drops the per-span column.

Revision ID: b4e8d2f6a9c1
Revises: e5b2c8d4f1a7
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "b4e8d2f6a9c1"
down_revision: Union[str, None] = "e5b2c8d4f1a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The expressions below are copied from 77c1daaba46d rather than shared with it. A helper
# two migrations call is a helper that can be changed for the newer one, which is how a
# migration starts meaning something different from what it meant when it was written.


def _num(expr: str) -> str:
    """*expr* as a numeric, or NULL when the JSONB value is not a number.

    numeric covers any JSON number, so a count recorded as a string is skipped rather
    than failing the statement, and the sums below cannot overflow. Range is dealt with
    once, at the final cast.
    """
    return f"(CASE WHEN jsonb_typeof({expr}) = 'number' THEN CAST({expr} AS numeric) END)"


# bigint and double precision both raise on a value outside their range, and a JSON number
# has neither's bounds. LEAST and GREATEST ignore NULL, so an unknown cost needs the CASE
# to stay unknown rather than become the ceiling.
_BIGINT_MAX = "9223372036854775807"
_BIGINT_MIN = "-9223372036854775808"
_FLOAT_MAX = "CAST(1e308 AS numeric)"


def _clamped(expr: str, low: str, high: str, sql_type: str) -> str:
    """*expr* cast to *sql_type*, held inside its range, with NULL preserved."""
    return (
        f"CASE WHEN {expr} IS NULL THEN NULL "
        f"ELSE CAST(GREATEST(LEAST({expr}, {high}), {low}) AS {sql_type}) END"
    )


def _as_tokens(expr: str) -> str:
    return _clamped(expr, _BIGINT_MIN, _BIGINT_MAX, "bigint")


def _as_cost(expr: str) -> str:
    return _clamped(expr, f"-{_FLOAT_MAX}", _FLOAT_MAX, "double precision")


def _span_key(name: str) -> str:
    """A span attribute, as a JSONB value."""
    return f"attributes->'{name}'"


# Each side is coalesced on its own, because NULL + 100 is NULL in SQL and would drop a
# span that reported only one of the two.
_SPAN_INPUT = f"COALESCE({_num(_span_key('ai.llm.tokens.input'))}, 0)"
_SPAN_OUTPUT = f"COALESCE({_num(_span_key('ai.llm.tokens.output'))}, 0)"

# A span's own total, falling back to input + output. A reported zero counts as missing.
_SPAN_TOKENS = (
    f"COALESCE(NULLIF({_num(_span_key('ai.llm.tokens.total'))}, 0), "
    f"{_SPAN_INPUT} + {_SPAN_OUTPUT}, 0)"
)

_IS_LLM_INVOKE = "attributes->>'ai.operation.type' = 'llm.invoke'"


def _raw_sum(value_expr: str) -> str:
    """Sum *value_expr* over this trace's llm.invoke spans, zero when it has none."""
    return f"COALESCE(SUM(CASE WHEN {_IS_LLM_INVOKE} THEN {value_expr} ELSE 0 END), 0)"


# costs.breakdown, or an empty array for a blob that has none. jsonb_array_elements raises
# on anything that is not an array, including the common missing-key NULL.
_BREAKDOWN = (
    "CASE WHEN jsonb_typeof(p.enriched_data->'costs'->'breakdown') = 'array' "
    "THEN p.enriched_data->'costs'->'breakdown' ELSE '[]'::jsonb END"
)


def _entry_key(name: str) -> str:
    """A cost-breakdown entry's field, as a JSONB value."""
    return f"e.value->'{name}'"


_ENTRY_TOKENS = (
    f"COALESCE(NULLIF({_num(_entry_key('total_tokens'))}, 0), "
    f"COALESCE({_num(_entry_key('input_tokens'))}, 0) "
    f"+ COALESCE({_num(_entry_key('output_tokens'))}, 0), 0)"
)


def _costs_key(name: str) -> str:
    """A trace-level figure from the rolled-up enrichment."""
    return f"r.enriched_data->'costs'->'{name}'"


# Moves each trace's newest blob onto its usage row, creating that row when the trace has
# none. A created row needs its figures too, and they are rolled up here rather than by
# the app's refresh: that reads trace_usage through the ORM model, so the first migration
# to add a column to this table would make this one select a column it has not created.
#
# A row that already exists keeps its figures. Only the blob is new.
_MOVE_BLOBS = sa.text(f"""
WITH scoped AS (
    SELECT * FROM trace
    WHERE organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
      AND deleted_at IS NULL
),
newest AS (
    SELECT DISTINCT ON (trace_id) id
    FROM scoped
    WHERE processed_at IS NOT NULL
    ORDER BY trace_id, processed_at DESC
),
blobs AS (
    SELECT t.organization_id, t.project_id, t.trace_id, t.test_run_id, t.enriched_data
    FROM scoped t JOIN newest ON newest.id = t.id
    WHERE t.enriched_data IS NOT NULL AND t.enriched_data <> '{{}}'::jsonb
),
per_trace AS (
    SELECT
        trace_id,
        -- every span row of a trace carries the same blob, so any one of them will do
        (array_agg(enriched_data) FILTER (
            WHERE jsonb_typeof(enriched_data) = 'object' AND enriched_data <> '{{}}'::jsonb
        ))[1] AS enriched_data,
        {_raw_sum(_SPAN_TOKENS)} AS raw_tokens,
        {_raw_sum(_SPAN_INPUT)} AS raw_input_tokens,
        {_raw_sum(_SPAN_OUTPUT)} AS raw_output_tokens
    FROM scoped
    GROUP BY trace_id
),
rolled AS (
    SELECT p.*,
           b.b_total_tokens, b.b_input_tokens, b.b_output_tokens,
           b.b_total_cost, b.b_input_cost, b.b_output_cost
    FROM per_trace p
    LEFT JOIN LATERAL (
        SELECT SUM({_ENTRY_TOKENS}) AS b_total_tokens,
               SUM({_num(_entry_key("input_tokens"))}) AS b_input_tokens,
               SUM({_num(_entry_key("output_tokens"))}) AS b_output_tokens,
               SUM({_num(_entry_key("total_cost_usd"))}) AS b_total_cost,
               SUM({_num(_entry_key("input_cost_usd"))}) AS b_input_cost,
               SUM({_num(_entry_key("output_cost_usd"))}) AS b_output_cost
        FROM jsonb_array_elements({_BREAKDOWN}) AS e(value)
    ) b ON TRUE
),
pairs AS (
    SELECT DISTINCT p.trace_id,
           e.value->>'model_name' AS model_name,
           e.value->>'provider' AS provider
    FROM per_trace p,
         LATERAL jsonb_array_elements({_BREAKDOWN}) AS e(value)
    WHERE e.value->>'model_name' IS NOT NULL
    UNION
    SELECT DISTINCT s.trace_id,
           s.attributes->>'ai.model.name',
           s.attributes->>'ai.model.provider'
    FROM scoped s
    WHERE s.attributes->>'ai.operation.type' = 'llm.invoke'
      AND s.attributes->>'ai.model.name' IS NOT NULL
),
models_used AS (
    SELECT trace_id,
           jsonb_agg(jsonb_build_array(model_name, provider)
                     ORDER BY model_name, COALESCE(provider, '')) AS models
    FROM pairs
    GROUP BY trace_id
),
final AS (
    SELECT r.trace_id,
           COALESCE(COALESCE({_num(_costs_key("total_input_tokens"))},
                             r.b_input_tokens), r.raw_input_tokens, 0) AS tok_input,
           COALESCE(COALESCE({_num(_costs_key("total_output_tokens"))},
                             r.b_output_tokens), r.raw_output_tokens, 0) AS tok_output,
           COALESCE(COALESCE({_num(_costs_key("total_tokens"))},
                             r.b_total_tokens), r.raw_tokens, 0) AS tok_total,
           COALESCE({_num(_costs_key("total_input_cost_usd"))}, r.b_input_cost, 0)
               AS cost_input,
           COALESCE({_num(_costs_key("total_output_cost_usd"))}, r.b_output_cost, 0)
               AS cost_output,
           -- NULL, not zero: it is the only way to tell a trace priced at nothing from
           -- one nothing could price.
           COALESCE({_num(_costs_key("total_cost_usd"))}, r.b_total_cost) AS cost_total
    FROM rolled r
)
INSERT INTO trace_usage (
    organization_id, project_id, trace_id, test_run_id, enriched_data,
    input_tokens, output_tokens, total_tokens,
    input_cost_usd, output_cost_usd, total_cost_usd, models
)
SELECT b.organization_id, b.project_id, b.trace_id, b.test_run_id, b.enriched_data,
       {_as_tokens("f.tok_input")},
       {_as_tokens("f.tok_output")},
       {_as_tokens("f.tok_total")},
       {_as_cost("f.cost_input")},
       {_as_cost("f.cost_output")},
       {_as_cost("f.cost_total")},
       COALESCE(m.models, '[]'::jsonb)
FROM blobs b
JOIN final f ON f.trace_id = b.trace_id
LEFT JOIN models_used m ON m.trace_id = b.trace_id
ON CONFLICT (organization_id, trace_id)
DO UPDATE SET enriched_data = EXCLUDED.enriched_data
""")

_COPY_BACK = sa.text("""
    UPDATE trace t
    SET enriched_data = tu.enriched_data
    FROM trace_usage tu
    WHERE tu.organization_id = t.organization_id
      AND tu.trace_id = t.trace_id
      AND tu.enriched_data IS NOT NULL
      AND t.organization_id = CAST(:org_id AS uuid)
      AND t.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")


def upgrade() -> None:
    op.add_column("trace_usage", sa.Column("enriched_data", postgresql.JSONB(), nullable=True))

    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        if project_id is None:
            continue  # trace.project_id is NOT NULL
        conn.execute(_MOVE_BLOBS, {"org_id": org_id, "project_id": project_id})

    op.drop_column("trace", "enriched_data")


def downgrade() -> None:
    op.add_column(
        "trace",
        sa.Column(
            "enriched_data",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=True,
        ),
    )
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        if project_id is None:
            continue
        conn.execute(_COPY_BACK, {"org_id": org_id, "project_id": project_id})
    op.drop_column("trace_usage", "enriched_data")
