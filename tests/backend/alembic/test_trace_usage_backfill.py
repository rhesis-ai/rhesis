"""77c1daaba46d: the trace_usage backfill rolls spans up in SQL.

The backfill used to call ``crud.trace_usage``, which follows the current models. Seven
revisions later ``b4e8d2f6a9c1`` adds ``trace_usage.enriched_data`` and drops
``trace.enriched_data``, so at this revision the app's rollup selects a column that does
not exist yet: every trace failed, each one was retried alone, and the job hit its
deadline having written nothing.

The SQL under test is pinned to this revision's schema, where enrichment still lives on
``trace``. Head has moved past that, so each test shadows ``trace`` and ``trace_usage``
with temp tables in the revision's shape -- ``pg_temp`` comes first in the search path,
so the statement binds to those.
"""

import importlib.util
import json
import os
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "add_trace_usage_77c1daaba46d", _VERSIONS / "77c1daaba46d_add_trace_usage_table.py"
)
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)

ORG = str(uuid.uuid4())
PROJECT = str(uuid.uuid4())

_TRACE_AS_OF_REVISION = """
CREATE TEMP TABLE trace (
    id uuid DEFAULT gen_random_uuid(),
    organization_id uuid, project_id uuid, trace_id varchar(32), span_id varchar(16),
    test_run_id uuid, deleted_at timestamptz,
    attributes jsonb DEFAULT '{}'::jsonb, enriched_data jsonb
) ON COMMIT DROP
"""

_TRACE_USAGE_AS_OF_REVISION = """
CREATE TEMP TABLE trace_usage (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    organization_id uuid NOT NULL, project_id uuid NOT NULL,
    trace_id varchar(32) NOT NULL, test_run_id uuid,
    input_tokens bigint NOT NULL DEFAULT 0, output_tokens bigint NOT NULL DEFAULT 0,
    total_tokens bigint NOT NULL DEFAULT 0,
    input_cost_usd double precision NOT NULL DEFAULT 0,
    output_cost_usd double precision NOT NULL DEFAULT 0,
    total_cost_usd double precision,
    models jsonb NOT NULL DEFAULT '[]'::jsonb,
    CONSTRAINT uq_trace_usage_org_trace UNIQUE (organization_id, trace_id)
) ON COMMIT DROP
"""


def llm_span(total=None, inp=None, out=None, model=None, provider=None, operation="llm.invoke"):
    """Span attributes as the SDK records them."""
    attrs = {"ai.operation.type": operation}
    for key, value in (
        ("ai.llm.tokens.total", total),
        ("ai.llm.tokens.input", inp),
        ("ai.llm.tokens.output", out),
        ("ai.model.name", model),
        ("ai.model.provider", provider),
    ):
        if value is not None:
            attrs[key] = value
    return attrs


@pytest.fixture
def backfill(test_db):
    """Run the migration's statement over one scope and return the rows it wrote."""
    conn = test_db.connection()
    conn.execute(sa.text(_TRACE_AS_OF_REVISION))
    conn.execute(sa.text(_TRACE_USAGE_AS_OF_REVISION))

    def run(spans):
        for index, (trace_id, attributes, enriched) in enumerate(spans):
            conn.execute(
                sa.text(
                    "INSERT INTO trace (organization_id, project_id, trace_id, span_id,"
                    " attributes, enriched_data) VALUES (CAST(:org AS uuid),"
                    " CAST(:project AS uuid), :trace_id, :span_id, CAST(:attrs AS jsonb),"
                    " CAST(:enriched AS jsonb))"
                ),
                {
                    "org": ORG,
                    "project": PROJECT,
                    "trace_id": trace_id,
                    "span_id": f"{index:016d}",
                    "attrs": json.dumps(attributes),
                    "enriched": json.dumps(enriched) if enriched is not None else None,
                },
            )
        conn.execute(migration._BACKFILL_SCOPE, {"org_id": ORG, "project_id": PROJECT})
        rows = conn.execute(
            sa.text(
                "SELECT trace_id, input_tokens, output_tokens, total_tokens, input_cost_usd,"
                " output_cost_usd, total_cost_usd, models FROM trace_usage ORDER BY trace_id"
            )
        ).mappings()
        return {row["trace_id"]: dict(row) for row in rows}

    return run


def test_raw_span_tokens_when_nothing_is_enriched(backfill):
    rows = backfill([("t1", llm_span(total=30, inp=10, out=20), None)])

    assert rows["t1"]["total_tokens"] == 30
    assert rows["t1"]["input_tokens"] == 10
    assert rows["t1"]["output_tokens"] == 20
    # Nothing could price it, so the cost is unknown rather than zero.
    assert rows["t1"]["total_cost_usd"] is None


def test_one_row_per_trace_and_enrichment_is_not_multiplied(backfill):
    """The regression that matters: enrichment repeats on every span row of a trace."""
    enriched = {"costs": {"total_tokens": 100, "total_cost_usd": 0.5}}
    rows = backfill(
        [
            ("t1", llm_span(total=30), enriched),
            ("t1", llm_span(total=30), enriched),
            ("t1", llm_span(total=30), enriched),
        ]
    )

    assert len(rows) == 1
    assert rows["t1"]["total_tokens"] == 100  # not 300
    assert rows["t1"]["total_cost_usd"] == 0.5  # not 1.5


def test_raw_sum_covers_every_llm_span_of_a_trace(backfill):
    rows = backfill([("t1", llm_span(total=30), None), ("t1", llm_span(total=12), None)])

    assert rows["t1"]["total_tokens"] == 42


def test_only_llm_invoke_spans_are_counted(backfill):
    """Agent spans repeat their children's tokens; counting them double-counts."""
    rows = backfill(
        [
            ("t1", llm_span(total=30), None),
            ("t1", llm_span(total=999, operation="agent.run"), None),
        ]
    )

    assert rows["t1"]["total_tokens"] == 30


def test_breakdown_fills_in_for_a_blob_with_no_trace_level_totals(backfill):
    enriched = {
        "costs": {
            "breakdown": [
                {
                    "input_tokens": 5,
                    "output_tokens": 7,
                    "input_cost_usd": 0.1,
                    "output_cost_usd": 0.2,
                    "total_cost_usd": 0.3,
                },
                {"input_tokens": 1, "output_tokens": 2, "total_cost_usd": 0.4},
            ]
        }
    }
    rows = backfill([("t1", llm_span(total=1), enriched)])

    assert rows["t1"]["input_tokens"] == 6
    assert rows["t1"]["output_tokens"] == 9
    assert rows["t1"]["total_tokens"] == 15  # 5+7 then 1+2, per entry
    assert rows["t1"]["total_cost_usd"] == pytest.approx(0.7)


def test_trace_level_totals_win_over_the_breakdown(backfill):
    enriched = {
        "costs": {
            "total_tokens": 50,
            "total_cost_usd": 1.25,
            "breakdown": [{"input_tokens": 1, "output_tokens": 1, "total_cost_usd": 9.0}],
        }
    }
    rows = backfill([("t1", llm_span(total=7), enriched)])

    assert rows["t1"]["total_tokens"] == 50
    assert rows["t1"]["total_cost_usd"] == 1.25


def test_a_reported_zero_total_falls_back_to_the_two_sides(backfill):
    rows = backfill([("t1", llm_span(total=0, inp=4, out=6), None)])

    assert rows["t1"]["total_tokens"] == 10


def test_a_span_reporting_one_side_only_still_counts(backfill):
    """NULL + 100 is NULL in SQL, which would drop the span entirely."""
    rows = backfill([("t1", llm_span(inp=8), None)])

    assert rows["t1"]["total_tokens"] == 8
    assert rows["t1"]["input_tokens"] == 8


def test_a_non_numeric_token_count_does_not_fail_the_backfill(backfill):
    """The app rollup cast straight to float and took every other trace down with it."""
    rows = backfill(
        [("t1", llm_span(total="not a number"), None), ("t2", llm_span(total=11), None)]
    )

    assert rows["t1"]["total_tokens"] == 0
    assert rows["t2"]["total_tokens"] == 11


def test_models_come_from_the_breakdown_and_from_span_attributes(backfill):
    enriched = {"costs": {"breakdown": [{"model_name": "gemini-2.5-flash", "provider": None}]}}
    rows = backfill([("t1", llm_span(total=1, model="gpt-4o", provider="openai"), enriched)])

    assert rows["t1"]["models"] == [["gemini-2.5-flash", None], ["gpt-4o", "openai"]]


def test_models_are_deduplicated(backfill):
    rows = backfill(
        [
            ("t1", llm_span(total=1, model="gpt-4o", provider="openai"), None),
            ("t1", llm_span(total=1, model="gpt-4o", provider="openai"), None),
        ]
    )

    assert rows["t1"]["models"] == [["gpt-4o", "openai"]]


def test_a_trace_with_no_models_gets_an_empty_list(backfill):
    rows = backfill([("t1", llm_span(total=1), None)])

    assert rows["t1"]["models"] == []


def test_every_trace_in_scope_gets_a_row(backfill):
    rows = backfill(
        [
            ("t1", llm_span(total=1), None),
            ("t2", llm_span(total=2), None),
            ("t3", llm_span(total=3), None),
        ]
    )

    assert sorted(rows) == ["t1", "t2", "t3"]


def test_a_trace_split_across_two_projects_does_not_fail_the_migration(test_db):
    """The unique constraint is on (organization_id, trace_id), not the project."""
    conn = test_db.connection()
    conn.execute(sa.text(_TRACE_AS_OF_REVISION))
    conn.execute(sa.text(_TRACE_USAGE_AS_OF_REVISION))
    other_project = str(uuid.uuid4())

    for index, project in enumerate((PROJECT, other_project)):
        conn.execute(
            sa.text(
                "INSERT INTO trace (organization_id, project_id, trace_id, span_id, attributes)"
                " VALUES (CAST(:org AS uuid), CAST(:project AS uuid), 'shared', :span_id,"
                " CAST(:attrs AS jsonb))"
            ),
            {
                "org": ORG,
                "project": project,
                "span_id": f"{index:016d}",
                "attrs": json.dumps(llm_span(total=5)),
            },
        )

    for project in (PROJECT, other_project):
        conn.execute(migration._BACKFILL_SCOPE, {"org_id": ORG, "project_id": project})

    rows = conn.execute(sa.text("SELECT count(*) FROM trace_usage")).scalar()
    assert rows == 1


# A self-hosted instance holds whatever its SDK, its OTLP exporters and its own
# instrumentation wrote. None of the shapes below appear in our data, and each one would
# have failed the whole statement -- and so the upgrade -- before it was guarded.


def test_a_token_count_wider_than_bigint_does_not_fail_the_backfill(backfill):
    """Summed in numeric and clamped at the cast, rather than raising 'bigint out of range'."""
    rows = backfill([("t1", llm_span(total=10**30), None), ("t2", llm_span(total=3), None)])

    assert rows["t1"]["total_tokens"] == 9223372036854775807
    assert rows["t2"]["total_tokens"] == 3


def test_a_cost_wider_than_float8_does_not_fail_the_backfill(backfill):
    """1e400 is a valid JSON number and a valid jsonb, but not a valid float8."""
    enriched = {"costs": {"total_cost_usd": float("1e308") * 10 if False else 1e308}}
    rows = backfill([("t1", llm_span(total=1), enriched)])

    assert rows["t1"]["total_cost_usd"] == pytest.approx(1e308)


def test_a_json_number_too_wide_for_float8_is_clamped(backfill, test_db):
    """Written as raw JSON, because Python cannot hold 1e400 as a float."""
    conn = test_db.connection()
    backfill([("t1", llm_span(total=1), None)])
    conn.execute(
        sa.text(
            'UPDATE trace SET enriched_data = CAST(\'{"costs": {"total_cost_usd": 1e400}}\''
            " AS jsonb)"
        )
    )
    conn.execute(sa.text("DELETE FROM trace_usage"))
    conn.execute(migration._BACKFILL_SCOPE, {"org_id": ORG, "project_id": PROJECT})

    cost = conn.execute(sa.text("SELECT total_cost_usd FROM trace_usage")).scalar()
    assert cost == pytest.approx(1e308)


def test_an_unknown_cost_stays_unknown_rather_than_hitting_the_ceiling(backfill):
    """LEAST and GREATEST ignore NULL, so clamping an unknown would invent 1e308."""
    rows = backfill([("t1", llm_span(total=5), None)])

    assert rows["t1"]["total_cost_usd"] is None


@pytest.mark.parametrize(
    "attributes",
    ["a bare string", 42, ["a", "list"], {"ai.operation.type": {"nested": "object"}}],
    ids=["string", "number", "list", "nested-operation-type"],
)
def test_span_attributes_that_are_not_the_expected_shape(backfill, attributes):
    rows = backfill([("t1", attributes, None)])

    assert rows["t1"]["total_tokens"] == 0


@pytest.mark.parametrize(
    "enriched",
    [
        "a bare string",
        42,
        ["a", "list"],
        {"costs": "not an object"},
        {"costs": {"breakdown": "not an array"}},
        {"costs": {"breakdown": 7}},
        {"costs": {"breakdown": {"not": "an array"}}},
        {"costs": {"total_tokens": "a string"}},
        {"costs": {"total_cost_usd": []}},
    ],
    ids=[
        "string",
        "number",
        "list",
        "costs-scalar",
        "breakdown-string",
        "breakdown-number",
        "breakdown-object",
        "total-tokens-string",
        "cost-list",
    ],
)
def test_enrichment_that_is_not_the_expected_shape(backfill, enriched):
    """Each of these falls back to the raw span sum instead of raising."""
    rows = backfill([("t1", llm_span(total=9), enriched)])

    assert rows["t1"]["total_tokens"] == 9


def test_a_negative_token_count_is_stored_rather_than_rejected(backfill):
    rows = backfill([("t1", llm_span(total=-5), None)])

    assert rows["t1"]["total_tokens"] == -5


def test_a_fractional_token_count_is_rounded_not_rejected(backfill):
    rows = backfill([("t1", llm_span(total=2.6), None)])

    assert rows["t1"]["total_tokens"] == 3


def test_a_trace_with_no_enrichment_and_no_llm_spans_still_gets_a_row(backfill):
    rows = backfill([("t1", llm_span(operation="tool.invoke"), None)])

    assert rows["t1"]["total_tokens"] == 0
    assert rows["t1"]["models"] == []


@pytest.mark.parametrize(
    "breakdown",
    [[1, 2, 3], ["a string"], [{"no": "token fields"}]],
    ids=["numbers", "strings", "objects-without-token-fields"],
)
def test_a_breakdown_whose_entries_carry_no_tokens_reads_as_zero(backfill, breakdown):
    """Zero, not the raw span sum, because that is what the app's rollup reports.

    ``_breakdown_entry_total_tokens`` coalesces each missing field to 0, so a breakdown
    that has entries sums to 0 and never reaches the raw fallback. Storing anything else
    would put this row out of step with the figure ``refresh_trace_usage`` recomputes the
    next time one of the trace's spans is written.
    """
    rows = backfill([("t1", llm_span(total=9), {"costs": {"breakdown": breakdown}})])

    assert rows["t1"]["total_tokens"] == 0


def test_json_null_attributes_and_enrichment(test_db):
    """``attributes`` is NOT NULL, but nothing stops it holding the JSON value null."""
    conn = test_db.connection()
    conn.execute(sa.text(_TRACE_AS_OF_REVISION))
    conn.execute(sa.text(_TRACE_USAGE_AS_OF_REVISION))
    conn.execute(
        sa.text(
            "INSERT INTO trace (organization_id, project_id, trace_id, span_id, attributes,"
            " enriched_data) VALUES (CAST(:org AS uuid), CAST(:project AS uuid), 't1', '0',"
            " 'null'::jsonb, 'null'::jsonb)"
        ),
        {"org": ORG, "project": PROJECT},
    )
    conn.execute(migration._BACKFILL_SCOPE, {"org_id": ORG, "project_id": PROJECT})

    row = conn.execute(
        sa.text("SELECT total_tokens, total_cost_usd, models FROM trace_usage")
    ).one()
    assert row.total_tokens == 0
    assert row.total_cost_usd is None
    assert row.models == []


def test_an_empty_scope_writes_nothing_and_does_not_fail(test_db):
    conn = test_db.connection()
    conn.execute(sa.text(_TRACE_AS_OF_REVISION))
    conn.execute(sa.text(_TRACE_USAGE_AS_OF_REVISION))

    conn.execute(migration._BACKFILL_SCOPE, {"org_id": ORG, "project_id": str(uuid.uuid4())})

    assert conn.execute(sa.text("SELECT count(*) FROM trace_usage")).scalar() == 0
