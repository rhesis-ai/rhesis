"""SQL for the token and cost figures that live in trace JSONB.

Tokens sit in ``Trace.attributes`` per span; costs sit in ``Trace.enriched_data``, which
``mark_trace_processed`` writes onto *every* span row of the trace. Anything that sums the
enriched blob across span rows multiplies it by the span count, so every read collapses to
one row per ``trace_id`` first -- that is what ``per_trace_usage_subquery`` is for.

One copy of these expressions, because the traces list, the metrics rollup and the
test-run rollup have to produce the same number for the same trace or the UI contradicts
itself.
"""

from typing import Any, Optional, Sequence
from uuid import UUID

from sqlalchemy import and_, case, column, false, func, literal, or_, select, true, type_coerce
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy.orm import Session, aliased

from rhesis.backend.app import models
from rhesis.backend.app.constants import AISpanAttributes, EnrichedDataKeys


def is_llm_invoke(attributes) -> Any:
    """Predicate for the only spans that carry countable usage.

    Agent-run spans repeat their children's tokens as an aggregate and embedding spans
    carry tokens enrichment never priced, so both are excluded -- the same filter
    ``calculate_token_costs`` applies, which is what keeps SQL and Python agreeing.
    """
    return (
        attributes[AISpanAttributes.OPERATION_TYPE].as_string()
        == AISpanAttributes.OPERATION_LLM_INVOKE
    )


def span_token_expr(attributes, key: str) -> Any:
    """One side of a span's token count, as a float, defaulting to zero."""
    return func.coalesce(attributes[key].as_float(), 0.0)


def span_total_tokens_expr(attributes) -> Any:
    """Per-span token total in SQL, matching ``_span_token_counts`` in enrichment/core.py.

    Falls back to ``input + output`` when no total was reported, and treats a reported
    zero as missing when either side is non-zero. That combination is contradictory and
    only reachable through hand-set OTLP attributes or ``create_llm_attributes`` with a
    single side, never through a shipped integration; trusting the zero would undercount.

    Each side is coalesced separately because ``NULL + 100`` is ``NULL`` in SQL, which
    would otherwise drop a span that reported only one of the two.
    """
    return func.coalesce(
        func.nullif(attributes[AISpanAttributes.TOKENS_TOTAL].as_float(), 0.0),
        span_token_expr(attributes, AISpanAttributes.TOKENS_INPUT)
        + span_token_expr(attributes, AISpanAttributes.TOKENS_OUTPUT),
        0.0,
    )


def _llm_span_sum(attributes, value_expr) -> Any:
    """Sum *value_expr* over the llm.invoke spans only, zero when there are none."""
    return func.coalesce(func.sum(case((is_llm_invoke(attributes), value_expr), else_=0.0)), 0.0)


def _breakdown_entries(enriched_data, name: str):
    """The rows of a trace's cost breakdown, as a table-valued expression."""
    return func.jsonb_array_elements(
        enriched_data[EnrichedDataKeys.COSTS][EnrichedDataKeys.BREAKDOWN]
    ).table_valued(column("value", JSONB), name=name)


def _breakdown_sum(enriched_data, entry_value_expr) -> Any:
    """Sum a per-entry expression across ``costs.breakdown``, NULL when there are none.

    Every blob enriched before the trace-level rollup existed still carries the same
    figures per span, so deriving them here is what lets the new totals appear on
    existing traces without a backfill or a re-enrichment pass.

    NULL rather than zero for a trace with no breakdown, which matters: the caller
    coalesces this against the raw span sum, and a zero here would swallow that fallback
    and report an unenriched trace as having spent nothing.

    Only reached when the rolled-up key is NULL, since ``coalesce`` short-circuits -- so
    it stops costing anything once a trace has been enriched by a current worker.
    """
    entries = _breakdown_entries(enriched_data, "breakdown_entry")

    return (
        select(func.sum(entry_value_expr(entries.c.value))).select_from(entries).scalar_subquery()
    )


def enriched_cost_expr(
    enriched_data, rollup_key: str, breakdown_key: str, *, default: Optional[float] = 0.0
) -> Any:
    """A trace-level cost figure: the rolled-up total, else summed from the breakdown.

    ``default`` is where a trace neither figure knows about lands. Zero suits a rollup,
    which sums many traces and wants a number for each. ``None`` suits ordering a list of
    single traces, where an unpriced one should read as unknown and sink under
    ``nullslast`` rather than claim to have cost nothing -- which is also what the list
    response shows for it, a dash rather than a zero.
    """
    fallbacks = [
        enriched_data[EnrichedDataKeys.COSTS][rollup_key].as_float(),
        _breakdown_sum(enriched_data, lambda entry: entry[breakdown_key].as_float()),
    ]
    if default is not None:
        fallbacks.append(default)
    return func.coalesce(*fallbacks)


def one_row_per_trace(db: Session, model, *filters):
    """A scope subquery holding exactly one row per trace.

    ``enriched_data`` is a trace-level blob that ``mark_trace_processed`` writes onto
    every span row, so anything unnesting it over a raw span scan does the same work once
    per span. On the dev instance that is 49,812 breakdown entries expanded where 1,014
    are needed -- 16.7 spans per trace, and it scales with span count rather than trace
    count.

    Prefers the most recently enriched span, for the reason ``_one_blob_per_trace`` gives.
    """
    return (
        db.query(model)
        .filter(*filters)
        .distinct(model.trace_id)
        .order_by(model.trace_id, model.processed_at.desc().nullslast())
        .subquery()
    )


def distinct_breakdown_pairs(db: Session, base) -> list:
    """Distinct (model name, provider exactly as recorded) pairs across the scope.

    Read from ``costs.breakdown`` and not from span attributes, because the breakdown is
    what the row displays and a filter has to agree with the thing beside it. The two
    genuinely differ: on the dev instance, spans stamp ``openai`` on a gemini-2.5-flash
    call while the breakdown entries for that model carry no provider at all, so the row
    shows gemini. Filtering on the attributes returned traces whose Model column said
    something else.

    The recorded provider is usually NULL -- it arrived after enrichment had already run
    over everything -- and those are placed from the model name by the caller, which
    needs LiteLLM.

    Give it a scope built by :func:`one_row_per_trace`: unnesting the breakdown over raw
    span rows repeats every entry once per span of its trace.
    """
    entries = _breakdown_entries(base.c.enriched_data, "provider_scope")
    model = entries.c.value[EnrichedDataKeys.MODEL_NAME].as_string()
    recorded = entries.c.value[EnrichedDataKeys.PROVIDER].as_string()

    return db.execute(
        select(model.label("model_name"), recorded.label("recorded"))
        .select_from(base)
        .join(entries, true())
        .where(model.isnot(None))
        .distinct()
    ).all()


def provider_breakdown_clause(enriched_data, recorded: Sequence[str], models: Sequence[str]) -> Any:
    """Match a trace whose breakdown holds an entry served by one of the providers.

    Two halves, because a provider reaches an entry two ways. An entry that recorded one
    is matched on that, which wins outright -- the same precedence ``resolve_provider``
    applies, so an entry whose provider its model name would not imply still lands where
    it was recorded. An entry that recorded nothing is matched on its model name, having
    been placed by LiteLLM beforehand.

    The recorded value must be NULL on the second half, not merely different: without
    that, an entry recorded as ``azure`` would also match a filter for ``openai`` purely
    because its model is an OpenAI one, which is the disagreement the record settles.

    A trace enrichment has not reached has no breakdown and so matches nothing, which is
    right: its Model column is a dash for the same reason.
    """
    if not recorded and not models:
        # Nothing in scope resolves to what was asked for, so nothing matches.
        return false()

    entries = _breakdown_entries(enriched_data, "provider_match")
    model = entries.c.value[EnrichedDataKeys.MODEL_NAME].as_string()
    recorded_col = entries.c.value[EnrichedDataKeys.PROVIDER].as_string()

    clauses = []
    if recorded:
        clauses.append(recorded_col.in_(list(recorded)))
    if models:
        clauses.append(and_(recorded_col.is_(None), model.in_(list(models))))

    return select(literal(1)).select_from(entries).where(or_(*clauses)).exists()


def trace_first_model_expr(enriched_data) -> Any:
    """One trace's alphabetically first priced model, NULL when it has none.

    Read from ``costs.breakdown`` rather than ``costs.models_used``, because the
    breakdown has been there since the first version of enrichment while ``models_used``
    arrived later -- and one is derived from the other, so they never disagree.

    Ordering a list by "model" has to pick one for a trace that used several; first
    alphabetically is the one the grid cell already shows before its "+N".
    """
    entries = func.jsonb_array_elements(
        enriched_data[EnrichedDataKeys.COSTS][EnrichedDataKeys.BREAKDOWN]
    ).table_valued(column("value", JSONB), name="model_entry")

    return (
        select(func.min(entries.c.value[EnrichedDataKeys.MODEL_NAME].as_string()))
        .select_from(entries)
        .scalar_subquery()
    )


def _breakdown_entry_total_tokens(entry) -> Any:
    """One breakdown entry's token total, matching ``_span_token_counts``.

    Trusts the reported total and falls back to input + output, which is what an entry
    written before per-span totals existed needs.
    """
    return func.coalesce(
        func.nullif(entry[EnrichedDataKeys.TOTAL_TOKENS].as_float(), 0.0),
        func.coalesce(entry[EnrichedDataKeys.INPUT_TOKENS].as_float(), 0.0)
        + func.coalesce(entry[EnrichedDataKeys.OUTPUT_TOKENS].as_float(), 0.0),
        0.0,
    )


def enriched_token_expr(enriched_data, rollup_key: str, breakdown_key: str) -> Any:
    """A trace-level token figure: the rolled-up total, else summed from the breakdown.

    The breakdown step is what keeps this in step with ``trace_usage_totals``, which
    derives the same figures in Python. Without it the two disagree for a blob that has
    a breakdown but no trace-level token totals.

    Stays NULL when neither source knows, so the caller can still fall back to the raw
    span sum for a trace enrichment has not reached.
    """
    return func.coalesce(
        enriched_data[EnrichedDataKeys.COSTS][rollup_key].as_float(),
        _breakdown_sum(
            enriched_data,
            _breakdown_entry_total_tokens
            if breakdown_key == EnrichedDataKeys.TOTAL_TOKENS
            else (lambda entry: entry[breakdown_key].as_float()),
        ),
    )


def run_spans_subquery(db: Session, organization_id=None, run_ids=None) -> Any:
    """Every span of the traces test runs own, each row carrying its run's ``test_run_id``.

    ``test_run_id`` is stamped on root spans only, so a scan filtered on it misses the
    llm.invoke children that carry the tokens, and a run reads zero until enrichment
    copies its totals onto the root. Joining back on ``trace_id`` brings the children in.

    Only the columns the usage rollups read. The tenant filter is explicit on both halves
    because this is nested as a plain subquery, which the ORM auto-filter does not reach.

    Args:
        organization_id: narrows to one organization; left out, every organization.
        run_ids: narrows to these runs; left out, every run.
    """
    trace = models.Trace
    root_filters = [trace.test_run_id.isnot(None), trace.deleted_at.is_(None)]
    span_filters = [trace.deleted_at.is_(None)]
    if run_ids is not None:
        root_filters.append(trace.test_run_id.in_(run_ids))
    if organization_id:
        org_filter = trace.organization_id == UUID(str(organization_id))
        root_filters.append(org_filter)
        span_filters.append(org_filter)

    # DISTINCT because a multi-turn trace has one root per turn, and each would
    # otherwise join its spans in again.
    roots = select(trace.trace_id, trace.test_run_id).where(*root_filters).distinct().subquery()

    return (
        db.query(
            roots.c.test_run_id.label("test_run_id"),
            trace.id,
            trace.trace_id,
            trace.attributes,
            trace.enriched_data,
            trace.processed_at,
        )
        .join(roots, roots.c.trace_id == trace.trace_id)
        .filter(*span_filters)
        .subquery()
    )


def _one_blob_per_trace(base, *, extra_columns: Sequence = ()) -> Any:
    """One ``enriched_data`` row per trace, to run the JSONB work on once.

    Every span row of a trace carries the same blob, so unpacking it per span repeats the
    work once per span, which made the test runs list take several seconds per page.

    Prefers the most recently enriched span. A span ingested after enrichment has
    ``processed_at`` NULL and an empty blob, and must not hide the trace's cost. Needs
    ``processed_at`` on *base*; ``mark_trace_processed`` writes it with the blob.
    """
    return (
        select(*extra_columns, base.c.trace_id, base.c.enriched_data)
        .distinct(base.c.trace_id)
        .order_by(base.c.trace_id, base.c.processed_at.desc().nullslast())
        .subquery()
    )


def _newest_blob(base) -> Any:
    """The trace's most recently enriched blob, picked inside an aggregate.

    Same choice as ``_one_blob_per_trace``, for use in a GROUP BY over the trace. Picks
    the newest span's id, then reads the blob off that one row. Aggregating the blob
    itself decompressed every span's copy to keep one: 10,095 copies for 921 traces on
    one page of the test runs list. Needs ``id`` and ``processed_at`` on *base*.
    """
    newest_span_id = func.array_agg(
        aggregate_order_by(base.c.id, base.c.processed_at.desc().nullslast())
    )[1]
    blob_span = aliased(models.Trace, name="blob_span")
    return type_coerce(
        select(blob_span.enriched_data).where(blob_span.id == newest_span_id).scalar_subquery(),
        JSONB,
    )


def per_trace_usage_subquery(db: Session, base, *, extra_group_by: Sequence = ()) -> Any:
    """Collapse a scanned set of span rows to one usage row per trace.

    The enriched columns are read from one blob per trace (see ``_newest_blob``).
    The ``raw_*`` columns are the pre-enrichment fallback, summed over llm.invoke spans
    only, so a trace ingested seconds ago reports the token figure it will keep once
    enrichment lands. Cost has no such fallback: it cannot be derived from span attributes.

    Args:
        base: a subquery over ``trace`` already narrowed to the caller's scope. Must carry
            ``id``, ``trace_id``, ``attributes`` and ``processed_at``.
        extra_group_by: further columns to carry through and group by alongside
            ``trace_id``, so a caller can roll the collapsed traces up again -- per test
            run, say. Must be functionally dependent on the trace, which ``test_run_id``
            is, or the collapse would split one trace across several rows.
    """
    attributes = base.c.attributes
    # One pass: the raw sums and the newest blob come out of the same GROUP BY. A join
    # of the two halves let a generic plan nested-loop them, re-scanning every span of
    # the scope once per trace.
    per_trace = (
        db.query(
            *(col.label(col.name) for col in extra_group_by),
            base.c.trace_id.label("trace_id"),
            _newest_blob(base).label("enriched_data"),
            _llm_span_sum(attributes, span_total_tokens_expr(attributes)).label("raw_tokens"),
            _llm_span_sum(
                attributes, span_token_expr(attributes, AISpanAttributes.TOKENS_INPUT)
            ).label("raw_input_tokens"),
            _llm_span_sum(
                attributes, span_token_expr(attributes, AISpanAttributes.TOKENS_OUTPUT)
            ).label("raw_output_tokens"),
        )
        .group_by(*extra_group_by, base.c.trace_id)
        .subquery()
    )
    enriched = per_trace.c.enriched_data

    return db.query(
        *(per_trace.c[col.name] for col in extra_group_by),
        per_trace.c.trace_id,
        enriched_token_expr(
            enriched, EnrichedDataKeys.TOTAL_TOKENS, EnrichedDataKeys.TOTAL_TOKENS
        ).label("enriched_tokens"),
        enriched_token_expr(
            enriched, EnrichedDataKeys.TOTAL_INPUT_TOKENS, EnrichedDataKeys.INPUT_TOKENS
        ).label("enriched_input_tokens"),
        enriched_token_expr(
            enriched, EnrichedDataKeys.TOTAL_OUTPUT_TOKENS, EnrichedDataKeys.OUTPUT_TOKENS
        ).label("enriched_output_tokens"),
        # Same breakdown fallback as the two halves below. Without it a blob that
        # carries a breakdown but no trace-level total reports zero cost beside a
        # non-zero input and output cost -- three figures from one trace that do not
        # add up.
        enriched_cost_expr(
            enriched, EnrichedDataKeys.TOTAL_COST_USD, EnrichedDataKeys.TOTAL_COST_USD
        ).label("cost_usd"),
        enriched_cost_expr(
            enriched, EnrichedDataKeys.TOTAL_INPUT_COST_USD, EnrichedDataKeys.INPUT_COST_USD
        ).label("input_cost_usd"),
        enriched_cost_expr(
            enriched, EnrichedDataKeys.TOTAL_OUTPUT_COST_USD, EnrichedDataKeys.OUTPUT_COST_USD
        ).label("output_cost_usd"),
        # The same cost figure again, but NULL where the two above bottom out at
        # zero. It is the only way to tell a trace priced at nothing from a trace
        # nothing could price, which the zero they share cannot express.
        enriched_cost_expr(
            enriched,
            EnrichedDataKeys.TOTAL_COST_USD,
            EnrichedDataKeys.TOTAL_COST_USD,
            default=None,
        ).label("known_cost_usd"),
        per_trace.c.raw_tokens,
        per_trace.c.raw_input_tokens,
        per_trace.c.raw_output_tokens,
    ).subquery()


def models_used_select(base, *, extra_columns: Sequence = ()) -> Any:
    """Distinct (model, reported provider) pairs over a scanned set of span rows.

    Reads the enrichment breakdown *and* raw span attributes, because neither alone
    covers every case. The breakdown names the priced model even where the span
    attributes disagree with it; attributes answer for a trace enrichment has not
    reached yet, which has no blob.

    The provider comes back as reported and is NULL for anything that stamped none --
    older breakdown entries never carried one. The caller finishes the job with
    ``resolve_provider``, since deriving a provider from a model name is a LiteLLM
    lookup, not something SQL can do.

    ``extra_columns`` are selected ahead of the pair in both branches, so a caller can
    group the result by something wider -- per test run, say.
    """
    blobs = _one_blob_per_trace(base, extra_columns=extra_columns)
    entries = func.jsonb_array_elements(
        blobs.c.enriched_data[EnrichedDataKeys.COSTS][EnrichedDataKeys.BREAKDOWN]
    ).table_valued(column("value", JSONB), name="breakdown_entry")

    enriched_model = entries.c.value[EnrichedDataKeys.MODEL_NAME].as_string()
    enriched_provider = entries.c.value[EnrichedDataKeys.PROVIDER].as_string()
    from_enrichment = (
        select(
            *(blobs.c[col.name] for col in extra_columns),
            enriched_model.label("model_name"),
            enriched_provider.label("provider"),
        )
        .select_from(blobs)
        .join(entries, true())
        .where(enriched_model.isnot(None))
        .distinct()
    )

    attributes = base.c.attributes
    span_model = attributes[AISpanAttributes.MODEL_NAME].as_string()
    span_provider = attributes[AISpanAttributes.MODEL_PROVIDER].as_string()
    from_attributes = (
        select(
            *extra_columns,
            span_model.label("model_name"),
            span_provider.label("provider"),
        )
        .select_from(base)
        .where(is_llm_invoke(attributes), span_model.isnot(None))
        .distinct()
    )

    return from_enrichment.union(from_attributes)


def models_used_rows(db: Session, base, *, extra_columns: Sequence = ()) -> list:
    """Execute :func:`models_used_select`. Sorting nests the selectable instead."""
    return db.execute(models_used_select(base, extra_columns=extra_columns)).all()


def coalesced_tokens(per_trace) -> Any:
    """Trace tokens as the response reports them: enriched when priced, raw until then."""
    return func.coalesce(per_trace.c.enriched_tokens, per_trace.c.raw_tokens, 0)


def coalesced_input_tokens(per_trace) -> Any:
    return func.coalesce(per_trace.c.enriched_input_tokens, per_trace.c.raw_input_tokens, 0)


def coalesced_output_tokens(per_trace) -> Any:
    return func.coalesce(per_trace.c.enriched_output_tokens, per_trace.c.raw_output_tokens, 0)


__all__ = [
    "coalesced_input_tokens",
    "coalesced_output_tokens",
    "coalesced_tokens",
    "enriched_cost_expr",
    "enriched_token_expr",
    "is_llm_invoke",
    "distinct_breakdown_pairs",
    "models_used_rows",
    "one_row_per_trace",
    "models_used_select",
    "per_trace_usage_subquery",
    "provider_breakdown_clause",
    "run_spans_subquery",
    "span_token_expr",
    "span_total_tokens_expr",
    "trace_first_model_expr",
]
