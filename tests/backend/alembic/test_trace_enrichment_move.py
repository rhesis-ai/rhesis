"""b4e8d2f6a9c1: moving each trace's enrichment onto its usage row.

The migration used to fill a created row's figures by calling
``crud.trace_usage.refresh_trace_usage_isolated``. That builds its SQL from the current
``TraceUsage`` model, so the first migration to add a column to that table would have made
this one select a column it has not created yet, exactly the way ``77c1daaba46d`` broke.
The rollup is pinned to this revision's schema instead.

Head has already dropped ``trace.enriched_data``, so each test shadows ``trace`` and
``trace_usage`` with temp tables in the revision's shape. ``pg_temp`` comes first in the
search path, so the statement binds to those.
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
    "move_enrichment_b4e8d2f6a9c1", _VERSIONS / "b4e8d2f6a9c1_store_trace_enrichment_once.py"
)
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)

ORG = str(uuid.uuid4())
PROJECT = str(uuid.uuid4())

_TRACE_AS_OF_REVISION = """
CREATE TEMP TABLE trace (
    id uuid DEFAULT gen_random_uuid(),
    organization_id uuid, project_id uuid, trace_id varchar(32), span_id varchar(16),
    test_run_id uuid, deleted_at timestamptz, processed_at timestamptz,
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
    enriched_data jsonb,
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
def move(test_db):
    """Run the migration's statement over one scope and return the usage rows."""
    conn = test_db.connection()
    conn.execute(sa.text(_TRACE_AS_OF_REVISION))
    conn.execute(sa.text(_TRACE_USAGE_AS_OF_REVISION))

    def add_usage_row(trace_id, **figures):
        columns = {"total_tokens": 0, "models": "[]", **figures}
        names = ", ".join(columns)
        values = ", ".join(f":{name}" for name in columns)
        conn.execute(
            sa.text(
                f"INSERT INTO trace_usage (organization_id, project_id, trace_id, {names})"
                f" VALUES (CAST(:org AS uuid), CAST(:project AS uuid), :trace_id, {values})"
            ),
            {"org": ORG, "project": PROJECT, "trace_id": trace_id, **columns},
        )

    def run(spans, existing=None):
        for trace_id, figures in (existing or {}).items():
            add_usage_row(trace_id, **figures)

        for index, span in enumerate(spans):
            trace_id, attributes, enriched = span[0], span[1], span[2]
            processed = span[3] if len(span) > 3 else index
            conn.execute(
                sa.text(
                    "INSERT INTO trace (organization_id, project_id, trace_id, span_id,"
                    " processed_at, attributes, enriched_data) VALUES (CAST(:org AS uuid),"
                    " CAST(:project AS uuid), :trace_id, :span_id,"
                    " now() + make_interval(secs => :processed), CAST(:attrs AS jsonb),"
                    " CAST(:enriched AS jsonb))"
                ),
                {
                    "org": ORG,
                    "project": PROJECT,
                    "trace_id": trace_id,
                    "span_id": f"{index:016d}",
                    "processed": float(processed),
                    "attrs": json.dumps(attributes),
                    "enriched": json.dumps(enriched) if enriched is not None else None,
                },
            )

        conn.execute(migration._MOVE_BLOBS, {"org_id": ORG, "project_id": PROJECT})
        rows = conn.execute(
            sa.text(
                "SELECT trace_id, input_tokens, output_tokens, total_tokens, input_cost_usd,"
                " output_cost_usd, total_cost_usd, models, enriched_data"
                " FROM trace_usage ORDER BY trace_id"
            )
        ).mappings()
        return {row["trace_id"]: dict(row) for row in rows}

    return run


# The bug this rewrite closes: a created row used to get its figures from app code.


def test_a_created_row_gets_its_figures_not_just_the_blob(move):
    enriched = {"costs": {"total_tokens": 100, "total_cost_usd": 0.5}}
    rows = move([("t1", llm_span(total=30), enriched)])

    assert rows["t1"]["enriched_data"] == enriched
    assert rows["t1"]["total_tokens"] == 100
    assert rows["t1"]["total_cost_usd"] == 0.5


def test_a_created_row_falls_back_to_the_raw_spans(move):
    """Enrichment with no costs block still needs figures from the spans."""
    rows = move([("t1", llm_span(total=30, inp=10, out=20), {"anomalies": []})])

    assert rows["t1"]["total_tokens"] == 30
    assert rows["t1"]["input_tokens"] == 10
    assert rows["t1"]["output_tokens"] == 20
    # Nothing could price it, so the cost is unknown rather than zero.
    assert rows["t1"]["total_cost_usd"] is None


def test_figures_come_from_every_span_of_the_trace(move):
    enriched = {"anomalies": []}
    rows = move([("t1", llm_span(total=30), enriched), ("t1", llm_span(total=12), enriched)])

    assert len(rows) == 1
    assert rows["t1"]["total_tokens"] == 42


def test_models_are_collected_for_a_created_row(move):
    rows = move([("t1", llm_span(total=5, model="gpt-4o", provider="openai"), {"costs": {}})])

    assert rows["t1"]["models"] == [["gpt-4o", "openai"]]


# A row that already exists keeps its figures. Only the blob is new.


def test_an_existing_row_keeps_its_figures(move):
    rows = move(
        [("t1", llm_span(total=30), {"costs": {"total_tokens": 999}})],
        existing={"t1": {"total_tokens": 7, "total_cost_usd": 1.25}},
    )

    assert rows["t1"]["total_tokens"] == 7
    assert rows["t1"]["total_cost_usd"] == 1.25
    assert rows["t1"]["enriched_data"] == {"costs": {"total_tokens": 999}}


def test_one_row_per_trace_however_many_spans_carry_the_blob(move):
    enriched = {"costs": {"total_tokens": 100}}
    rows = move([("t1", llm_span(total=30), enriched)] * 3)

    assert len(rows) == 1
    assert rows["t1"]["total_tokens"] == 100


# Which blob wins.


def test_the_newest_processed_span_supplies_the_blob(move):
    rows = move(
        [
            ("t1", llm_span(total=5), {"costs": {}, "tag": "old"}, 1),
            ("t1", llm_span(total=5), {"costs": {}, "tag": "new"}, 9),
            ("t1", llm_span(total=5), {"costs": {}, "tag": "middle"}, 5),
        ]
    )

    assert rows["t1"]["enriched_data"]["tag"] == "new"


def test_a_trace_with_no_enrichment_gets_no_row(move):
    rows = move([("t1", llm_span(total=30), None)])

    assert rows == {}


def test_an_empty_blob_is_not_moved(move):
    rows = move([("t1", llm_span(total=30), {})])

    assert rows == {}


# Shapes a self-hosted instance can hold. None of these may fail the upgrade.


@pytest.mark.parametrize(
    "enriched",
    [
        {"costs": "not an object"},
        {"costs": {"breakdown": "not an array"}},
        {"costs": {"breakdown": {"not": "an array"}}},
        {"costs": {"total_tokens": "forty"}},
        {"costs": {"total_cost_usd": None}},
        {"costs": {"breakdown": [1, 2, 3]}},
        {"costs": {"breakdown": [{"model_name": None}]}},
        {"costs": []},
        {"anomalies": None},
    ],
)
def test_malformed_enrichment_still_writes_a_row(move, enriched):
    rows = move([("t1", llm_span(total=30), enriched)])

    assert set(rows) == {"t1"}
    assert rows["t1"]["enriched_data"] == enriched


def test_a_token_count_wider_than_bigint_is_clamped_not_raised(move):
    rows = move([("t1", llm_span(total=30), {"costs": {"total_tokens": 10**30}})])

    assert rows["t1"]["total_tokens"] == 9223372036854775807


def test_a_cost_wider_than_float8_is_clamped_not_raised(move):
    rows = move([("t1", llm_span(total=30), {"costs": {"total_cost_usd": 10**400}})])

    assert rows["t1"]["total_cost_usd"] == pytest.approx(1e308)


def test_a_malformed_span_attribute_does_not_fail_the_trace(move):
    rows = move(
        [("t1", {"ai.operation.type": "llm.invoke", "ai.llm.tokens.total": "lots"}, {"x": 1})]
    )

    assert rows["t1"]["total_tokens"] == 0


def test_an_empty_scope_writes_nothing(move):
    assert move([]) == {}
