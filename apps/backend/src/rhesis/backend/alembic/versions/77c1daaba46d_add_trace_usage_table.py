"""Add the trace_usage table and fill it from the stored spans.

One row per trace with its token and cost totals and the models it used, so the test
runs list, its usage sorts and the run metrics stop rolling them up from every span.

Revision ID: 77c1daaba46d
Revises: 84de22e9850a
Create Date: 2026-11-30
"""

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes
from rhesis.backend.app.models.guid import GUID

revision: str = "77c1daaba46d"
down_revision: Union[str, None] = "84de22e9850a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

_TABLE = "trace_usage"

# Bodies from f4a91c3e7b52 (tenant_isolation) and b8d2f3e4a5c6 (project_isolation).
_TENANT_ISOLATION = f"""
    CREATE POLICY tenant_isolation ON {_TABLE} AS PERMISSIVE FOR ALL TO public
        USING (organization_id = (SELECT NULLIF(
            current_setting('app.current_organization', true), '')::uuid))
"""
_PROJECT_ISOLATION = f"""
    CREATE POLICY project_isolation ON {_TABLE}
        AS RESTRICTIVE
        FOR ALL
        USING (
            project_id = (SELECT NULLIF(current_setting('app.current_project', true), '')::uuid)
            OR project_id IS NULL
            OR (SELECT current_setting('app.current_organization', true)) = ''
        )
"""


def _num(expr: str) -> str:
    """*expr* as a numeric, or NULL when the JSONB value is not a number.

    Two things a self-hosted instance can hold that a bare cast would choke on, taking
    every other trace in the statement with it: a token count recorded as a string, and
    a number wider than float8. numeric covers any JSON number, so the sums below cannot
    overflow either; the range is dealt with once, at the final cast.
    """
    return f"(CASE WHEN jsonb_typeof({expr}) = 'number' THEN CAST({expr} AS numeric) END)"


# bigint and double precision both raise on a value outside their range, and a JSON
# number has neither's bounds. Clamping keeps an absurd figure absurd instead of failing
# an upgrade. LEAST and GREATEST ignore NULL, so an unknown cost needs the CASE to stay
# unknown rather than become the ceiling.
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


_SPAN = "attributes"
_IS_LLM_INVOKE = f"{_SPAN}->>'ai.operation.type' = 'llm.invoke'"


def _span_key(name: str) -> str:
    """A span attribute, as a JSONB value."""
    return f"{_SPAN}->'{name}'"


# Each side is coalesced on its own, because NULL + 100 is NULL in SQL and would drop a
# span that reported only one of the two.
_SPAN_INPUT = f"COALESCE({_num(_span_key('ai.llm.tokens.input'))}, 0)"
_SPAN_OUTPUT = f"COALESCE({_num(_span_key('ai.llm.tokens.output'))}, 0)"

# A span's own total, falling back to input + output. A reported zero counts as missing,
# matching span_total_tokens_expr in crud/usage_sql.py.
_SPAN_TOKENS = (
    f"COALESCE(NULLIF({_num(_span_key('ai.llm.tokens.total'))}, 0), "
    f"{_SPAN_INPUT} + {_SPAN_OUTPUT}, 0)"
)


def _raw_sum(value_expr: str) -> str:
    """Sum *value_expr* over this trace's llm.invoke spans, zero when it has none."""
    return f"COALESCE(SUM(CASE WHEN {_IS_LLM_INVOKE} THEN {value_expr} ELSE 0 END), 0)"


# costs.breakdown, or an empty array for a blob that has none. jsonb_array_elements
# raises on anything that is not an array, including the common missing-key NULL.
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


# One INSERT per tenant scope, in place of a chunked loop through app code.
#
# The rollup is the one in crud/usage_sql.py, rewritten against this revision's schema:
# enrichment still lives on ``trace.enriched_data`` here, and only moves onto
# ``trace_usage.enriched_data`` seven revisions later, in b4e8d2f6a9c1. Calling the app's
# rollup instead would read a column this revision has not created yet.
_BACKFILL_SCOPE = sa.text(f"""
INSERT INTO trace_usage (
    organization_id, project_id, trace_id, test_run_id,
    input_tokens, output_tokens, total_tokens,
    input_cost_usd, output_cost_usd, total_cost_usd, models
)
WITH scoped AS (
    SELECT * FROM trace
    WHERE organization_id = CAST(:org_id AS uuid)
      AND project_id = CAST(:project_id AS uuid)
      AND deleted_at IS NULL
),
per_trace AS (
    SELECT
        trace_id,
        CAST(MAX(CAST(project_id AS text)) AS uuid) AS project_id,
        -- test_run_id sits on whichever spans carried the test context, so take the one
        -- non-null value; Postgres has no max() for uuid.
        CAST(MAX(CAST(test_run_id AS text)) AS uuid) AS test_run_id,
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
    SELECT r.project_id, r.trace_id, r.test_run_id,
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
SELECT CAST(:org_id AS uuid),
       f.project_id,
       f.trace_id,
       f.test_run_id,
       {_as_tokens("f.tok_input")},
       {_as_tokens("f.tok_output")},
       {_as_tokens("f.tok_total")},
       {_as_cost("f.cost_input")},
       {_as_cost("f.cost_output")},
       {_as_cost("f.cost_total")},
       COALESCE(m.models, '[]'::jsonb)
FROM final f
LEFT JOIN models_used m ON m.trace_id = f.trace_id
WHERE f.project_id IS NOT NULL
-- Nothing stops one trace's spans from landing in two projects of the same org, and the
-- unique constraint is on (organization_id, trace_id). The upsert the app writes with
-- tolerates that; a plain INSERT would fail the whole migration on it.
ON CONFLICT ON CONSTRAINT uq_trace_usage_org_trace DO UPDATE SET
    project_id = EXCLUDED.project_id,
    test_run_id = EXCLUDED.test_run_id,
    input_tokens = EXCLUDED.input_tokens,
    output_tokens = EXCLUDED.output_tokens,
    total_tokens = EXCLUDED.total_tokens,
    input_cost_usd = EXCLUDED.input_cost_usd,
    output_cost_usd = EXCLUDED.output_cost_usd,
    total_cost_usd = EXCLUDED.total_cost_usd,
    models = EXCLUDED.models,
    updated_at = now()
""")


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column(
            "id",
            GUID(),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("nano_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("organization_id", GUID(), nullable=False),
        sa.Column(
            "project_id",
            GUID(),
            sa.ForeignKey("project.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("trace_id", sa.String(length=32), nullable=False),
        sa.Column(
            "test_run_id",
            GUID(),
            sa.ForeignKey("test_run.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("input_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("total_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("input_cost_usd", sa.Float(), server_default="0", nullable=False),
        sa.Column("output_cost_usd", sa.Float(), server_default="0", nullable=False),
        sa.Column("total_cost_usd", sa.Float(), nullable=True),
        sa.Column(
            "models", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.UniqueConstraint("organization_id", "trace_id", name="uq_trace_usage_org_trace"),
        sa.UniqueConstraint("nano_id", name="uq_trace_usage_nano_id"),
    )
    for column in ("id", "deleted_at", "organization_id", "project_id", "test_run_id"):
        op.create_index(f"ix_{_TABLE}_{column}", _TABLE, [column])

    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(_TENANT_ISOLATION)
    op.execute(_PROJECT_ISOLATION)

    _backfill()


def _backfill() -> None:
    """Write a usage row for every stored trace, one tenant scope at a time.

    One statement per scope. The rollup it runs is the one in ``crud/usage_sql.py``,
    rewritten here against this revision's schema rather than imported: app code follows
    the current models, and a data migration that calls it reads columns that later
    revisions add.

    Skipped when there are no spans, so a fresh install replaying this revision does no
    work.
    """
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM trace)")).scalar():
        return

    written = 0
    for org_id, project_id in iter_tenant_scopes(conn):
        if project_id is None:
            continue  # trace.project_id is NOT NULL
        result = conn.execute(_BACKFILL_SCOPE, {"org_id": org_id, "project_id": project_id})
        written += result.rowcount or 0

    logger.info("trace_usage backfill: %d trace(s)", written)


def downgrade() -> None:
    op.drop_table(_TABLE)
