"""Tests for per-run token and cost totals, and for ordering the list by them.

Two things are being guarded. The rollup has to collapse each trace before summing it
per run, the same trap the project-level rollup has. And the sort has to order the whole
organization's runs rather than the page it was handed -- a "most expensive first" list
that only reshuffles the newest page is worse than no sort at all, because it looks right.
"""

import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.schemas import SpanKind, StatusCode
from sqlalchemy import event
from sqlalchemy.dialects import postgresql

from rhesis.backend.app.constants import AISpanAttributes, TestExecutionContext
from rhesis.backend.app.crud.telemetry import (
    create_trace_spans,
    mark_trace_processed,
    move_spans_to_trace,
)
from rhesis.backend.app.crud.test_run import (
    get_test_runs,
    get_usage_statistics_for_runs,
)
from rhesis.backend.app.crud.trace_usage import (
    refresh_trace_usage_isolated,
    traces_without_usage,
)
from rhesis.backend.app.crud.usage_sql import (
    coalesced_input_tokens,
    coalesced_output_tokens,
    coalesced_tokens,
    per_trace_usage_subquery,
)
from rhesis.backend.app.models.trace import Trace
from rhesis.backend.app.models.trace_usage import TraceUsage
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate


def run_root_span(trace_id, project_id, test_run_id, *, span_id=None):
    """A run's root span, which is the only span test_run_id is stamped on."""
    now = datetime.now(timezone.utc)
    return OTELSpanCreate(
        trace_id=trace_id,
        span_id=span_id or uuid.uuid4().hex[:16],
        parent_span_id=None,
        project_id=project_id,
        environment="development",
        span_name="function.invoke",
        span_kind=SpanKind.SERVER,
        start_time=now,
        end_time=now + timedelta(seconds=1),
        status_code=StatusCode.OK,
        attributes={
            AIAttributes.OPERATION_TYPE: "function.invoke",
            TestExecutionContext.SpanAttributes.TEST_RUN_ID: str(test_run_id),
        },
    )


def llm_child_span(trace_id, project_id, parent_span_id, *, tokens):
    """An llm.invoke child, which carries the tokens but not test_run_id."""
    now = datetime.now(timezone.utc)
    return OTELSpanCreate(
        trace_id=trace_id,
        span_id=uuid.uuid4().hex[:16],
        parent_span_id=parent_span_id,
        project_id=project_id,
        environment="development",
        span_name="ai.llm.invoke",
        span_kind=SpanKind.CLIENT,
        start_time=now,
        end_time=now + timedelta(seconds=1),
        status_code=StatusCode.OK,
        attributes={
            AIAttributes.OPERATION_TYPE: "llm.invoke",
            AIAttributes.MODEL_NAME: "gpt-4",
            AIAttributes.LLM_TOKENS_INPUT: tokens[0],
            AIAttributes.LLM_TOKENS_OUTPUT: tokens[1],
            AIAttributes.LLM_TOKENS_TOTAL: tokens[0] + tokens[1],
        },
    )


def unenriched_trace_for_run(db, project_id, run_id, org_id, *, children, roots=1):
    """A run's trace as ingested, before enrichment: roots plus llm.invoke children."""
    trace_id = uuid.uuid4().hex
    root_spans = [run_root_span(trace_id, project_id, run_id) for _ in range(roots)]
    child_spans = [
        llm_child_span(trace_id, project_id, root_spans[0].span_id, tokens=tokens)
        for tokens in children
    ]
    create_trace_spans(db, root_spans + child_spans, organization_id=org_id)
    return trace_id


def blob(model, input_tokens, output_tokens, input_cost, output_cost):
    return {
        "costs": {
            "total_cost_usd": input_cost + output_cost,
            "total_cost_eur": (input_cost + output_cost) * 0.9,
            "total_input_cost_usd": input_cost,
            "total_output_cost_usd": output_cost,
            "total_input_tokens": input_tokens,
            "total_output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "models_used": [model],
            "providers_used": ["openai" if model.startswith("gpt") else "gemini"],
            "breakdown": [
                {
                    "span_id": uuid.uuid4().hex[:16],
                    "model_name": model,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                    "input_cost_usd": input_cost,
                    "output_cost_usd": output_cost,
                    "total_cost_usd": input_cost + output_cost,
                    "input_cost_eur": input_cost * 0.9,
                    "output_cost_eur": output_cost * 0.9,
                    "total_cost_eur": (input_cost + output_cost) * 0.9,
                }
            ],
        }
    }


def trace_for_run(db, project_id, run_id, org_id, *, model, tokens, costs, roots=1):
    """One priced trace attributed to a run, optionally with several root spans."""
    trace_id = uuid.uuid4().hex
    create_trace_spans(
        db,
        [run_root_span(trace_id, project_id, run_id) for _ in range(roots)],
        organization_id=org_id,
    )
    mark_trace_processed(db, trace_id, blob(model, tokens[0], tokens[1], costs[0], costs[1]))
    return trace_id


@pytest.mark.integration
class TestUsageStatisticsForRuns:
    """The per-run rollup behind the grid's usage columns."""

    def test_sums_a_run_s_traces(self, test_db, db_project, test_org_id, db_test_run):
        project_id = str(db_project.id)
        for _ in range(3):
            trace_for_run(
                test_db,
                project_id,
                db_test_run.id,
                test_org_id,
                model="gpt-4",
                tokens=(100, 50),
                costs=(0.01, 0.005),
            )

        stats = get_usage_statistics_for_runs(
            test_db, [db_test_run.id], organization_id=test_org_id
        )[str(db_test_run.id)]

        assert stats["total_tokens"] == 450
        assert stats["total_input_tokens"] == 300
        assert stats["total_output_tokens"] == 150
        assert stats["total_cost_usd"] == pytest.approx(0.045)
        assert stats["total_input_cost_usd"] == pytest.approx(0.03)
        assert stats["total_output_cost_usd"] == pytest.approx(0.015)

    def test_a_multi_root_trace_is_counted_once(
        self, test_db, db_project, test_org_id, db_test_run
    ):
        """A multi-turn conversation has one root span per turn under one trace_id.

        Every one of them carries the same enrichment blob, so summing the rows instead
        of collapsing the trace first would report three times the real cost. 28 traces
        in the database already have this shape.
        """
        trace_for_run(
            test_db,
            str(db_project.id),
            db_test_run.id,
            test_org_id,
            model="gpt-4",
            tokens=(100, 50),
            costs=(0.01, 0.005),
            roots=3,
        )

        stats = get_usage_statistics_for_runs(
            test_db, [db_test_run.id], organization_id=test_org_id
        )[str(db_test_run.id)]

        assert stats["total_tokens"] == 150
        assert stats["total_cost_usd"] == pytest.approx(0.015)

    def test_another_run_does_not_leak_in(
        self, test_db, db_project, test_org_id, db_test_run, db_test_run_running
    ):
        project_id = str(db_project.id)
        trace_for_run(
            test_db,
            project_id,
            db_test_run.id,
            test_org_id,
            model="gpt-4",
            tokens=(100, 50),
            costs=(0.01, 0.005),
        )
        trace_for_run(
            test_db,
            project_id,
            db_test_run_running.id,
            test_org_id,
            model="gpt-4",
            tokens=(900, 100),
            costs=(0.9, 0.1),
        )

        stats = get_usage_statistics_for_runs(
            test_db, [db_test_run.id, db_test_run_running.id], organization_id=test_org_id
        )

        assert stats[str(db_test_run.id)]["total_tokens"] == 150
        assert stats[str(db_test_run_running.id)]["total_tokens"] == 1000

    def test_a_run_with_no_traces_is_zero_filled(self, test_db, test_org_id, db_test_run):
        """So the caller can index unconditionally rather than guarding every read."""
        stats = get_usage_statistics_for_runs(
            test_db, [db_test_run.id], organization_id=test_org_id
        )[str(db_test_run.id)]

        assert stats["total_tokens"] == 0
        assert stats["total_cost_usd"] == 0
        assert stats["models"] == []
        assert stats["providers"] == []

    def test_collects_the_models_and_providers(self, test_db, db_project, test_org_id, db_test_run):
        project_id = str(db_project.id)
        for model in ("gpt-4", "gemini-2.0-flash", "gpt-4"):
            trace_for_run(
                test_db,
                project_id,
                db_test_run.id,
                test_org_id,
                model=model,
                tokens=(10, 5),
                costs=(0.001, 0.0005),
            )

        stats = get_usage_statistics_for_runs(
            test_db, [db_test_run.id], organization_id=test_org_id
        )[str(db_test_run.id)]

        assert stats["models"] == ["gemini-2.0-flash", "gpt-4"]
        assert stats["providers"] == ["gemini", "openai"]

    def test_no_run_ids_is_not_a_query(self, test_db, test_org_id):
        assert get_usage_statistics_for_runs(test_db, [], organization_id=test_org_id) == {}

    def test_tokens_count_before_enrichment(self, test_db, db_project, test_org_id, db_test_run):
        """The tokens sit on children that don't carry test_run_id, and must still count."""
        unenriched_trace_for_run(
            test_db,
            str(db_project.id),
            db_test_run.id,
            test_org_id,
            children=[(100, 20), (60, 20)],
        )

        stats = get_usage_statistics_for_runs(
            test_db, [db_test_run.id], organization_id=test_org_id
        )[str(db_test_run.id)]

        assert stats["total_tokens"] == 200
        assert stats["total_input_tokens"] == 160
        assert stats["total_output_tokens"] == 40
        assert stats["models"] == ["gpt-4"]

    def test_a_multi_root_trace_counts_its_children_once(
        self, test_db, db_project, test_org_id, db_test_run
    ):
        """One root per turn must not join the same children in once per root."""
        unenriched_trace_for_run(
            test_db,
            str(db_project.id),
            db_test_run.id,
            test_org_id,
            children=[(100, 50)],
            roots=3,
        )

        stats = get_usage_statistics_for_runs(
            test_db, [db_test_run.id], organization_id=test_org_id
        )[str(db_test_run.id)]

        assert stats["total_tokens"] == 150

    def test_a_legacy_blob_is_summed_from_its_breakdown_once(
        self, test_db, db_project, test_org_id, db_test_run
    ):
        """Blobs from older enrichment carry only a breakdown and total_cost_usd.

        The figures come from the breakdown, and must not repeat once per span row.
        """
        project_id = str(db_project.id)
        trace_id = unenriched_trace_for_run(
            test_db, project_id, db_test_run.id, test_org_id, children=[(100, 50), (40, 10)]
        )
        legacy = blob("gpt-4", 140, 60, 0.02, 0.01)
        for key in (
            "total_tokens",
            "total_input_tokens",
            "total_output_tokens",
            "total_input_cost_usd",
            "total_output_cost_usd",
            "models_used",
            "providers_used",
        ):
            del legacy["costs"][key]
        mark_trace_processed(test_db, trace_id, legacy)

        stats = get_usage_statistics_for_runs(
            test_db, [db_test_run.id], organization_id=test_org_id
        )[str(db_test_run.id)]

        assert stats["total_tokens"] == 200
        assert stats["total_input_tokens"] == 140
        assert stats["total_output_tokens"] == 60
        assert stats["total_cost_usd"] == pytest.approx(0.03)
        assert stats["total_input_cost_usd"] == pytest.approx(0.02)
        assert stats["total_output_cost_usd"] == pytest.approx(0.01)
        assert stats["models"] == ["gpt-4"]

    def test_a_span_ingested_after_enrichment_does_not_hide_the_cost(
        self, test_db, db_project, test_org_id, db_test_run
    ):
        """The late span has an empty blob; the trace's cost must still come from the others."""
        project_id = str(db_project.id)
        trace_id = trace_for_run(
            test_db,
            project_id,
            db_test_run.id,
            test_org_id,
            model="gpt-4",
            tokens=(100, 50),
            costs=(0.01, 0.005),
        )
        root_span_id = (
            test_db.query(Trace.span_id).filter(Trace.trace_id == trace_id).first().span_id
        )
        create_trace_spans(
            test_db,
            [llm_child_span(trace_id, project_id, root_span_id, tokens=(1, 1))],
            organization_id=test_org_id,
        )
        assert (
            test_db.query(Trace)
            .filter(Trace.trace_id == trace_id, Trace.processed_at.is_(None))
            .count()
            == 1
        )

        stats = get_usage_statistics_for_runs(
            test_db, [db_test_run.id], organization_id=test_org_id
        )[str(db_test_run.id)]

        assert stats["total_tokens"] == 150
        assert stats["total_cost_usd"] == pytest.approx(0.015)
        assert stats["models"] == ["gpt-4"]


@pytest.mark.integration
class TestSortingByUsage:
    """Ordering the whole organization's runs, not the page."""

    @pytest.fixture
    def three_priced_runs(self, test_db, db_project, test_org_id, db_test_run, db_test_run_running):
        """Two runs with very different spend, arranged so recency disagrees with cost.

        The expensive run is made the *older* of the two on purpose, so "ordered by what
        it spent" and "ordered by when it ran" give opposite answers. Without that, a
        regression where the usage sort silently fell back to the list's created_at
        default would still satisfy every assertion below.
        """
        project_id = str(db_project.id)
        cheap, expensive = db_test_run, db_test_run_running
        expensive.created_at = datetime.now(timezone.utc) - timedelta(days=7)
        cheap.created_at = datetime.now(timezone.utc)
        test_db.flush()

        trace_for_run(
            test_db,
            project_id,
            cheap.id,
            test_org_id,
            model="gpt-4",
            tokens=(100, 50),
            costs=(0.01, 0.005),
        )
        trace_for_run(
            test_db,
            project_id,
            expensive.id,
            test_org_id,
            model="alpha-model",
            tokens=(900, 100),
            costs=(0.9, 0.1),
        )
        return str(cheap.id), str(expensive.id)

    def _ordered_ids(self, db, org_id, sort_by, sort_order):
        runs = get_test_runs(
            db, skip=0, limit=100, sort_by=sort_by, sort_order=sort_order, organization_id=org_id
        )
        return [str(run.id) for run in runs]

    def test_orders_by_cost_descending(self, test_db, test_org_id, three_priced_runs):
        cheap, expensive = three_priced_runs

        ordered = self._ordered_ids(test_db, test_org_id, "total_cost_usd", "desc")

        assert ordered.index(expensive) < ordered.index(cheap)

    def test_orders_by_cost_ascending(self, test_db, test_org_id, three_priced_runs):
        cheap, expensive = three_priced_runs

        ordered = self._ordered_ids(test_db, test_org_id, "total_cost_usd", "asc")

        assert ordered.index(cheap) < ordered.index(expensive)

    def test_ascending_is_not_just_the_default_order_reversed(
        self, test_db, test_org_id, three_priced_runs
    ):
        """Guards the pair above: the two directions must actually differ."""
        ascending = self._ordered_ids(test_db, test_org_id, "total_cost_usd", "asc")
        descending = self._ordered_ids(test_db, test_org_id, "total_cost_usd", "desc")

        assert ascending == list(reversed(descending))

    def test_orders_by_tokens(self, test_db, test_org_id, three_priced_runs):
        fewer, more = three_priced_runs

        ordered = self._ordered_ids(test_db, test_org_id, "total_tokens", "desc")

        assert ordered.index(more) < ordered.index(fewer)

    def test_orders_by_the_input_output_split_independently(
        self, test_db, test_org_id, three_priced_runs
    ):
        cheap, expensive = three_priced_runs

        by_input = self._ordered_ids(test_db, test_org_id, "total_input_cost_usd", "desc")
        by_output = self._ordered_ids(test_db, test_org_id, "total_output_cost_usd", "desc")

        assert by_input.index(expensive) < by_input.index(cheap)
        assert by_output.index(expensive) < by_output.index(cheap)

    def test_orders_by_model_name(self, test_db, test_org_id, three_priced_runs):
        gpt_run, alpha_run = three_priced_runs

        ordered = self._ordered_ids(test_db, test_org_id, "model", "asc")

        assert ordered.index(alpha_run) < ordered.index(gpt_run)

    def test_orders_by_tokens_before_enrichment(
        self, test_db, db_project, test_org_id, db_test_run, db_test_run_running
    ):
        """Unenriched runs still sort by their children's tokens, not all at zero."""
        project_id = str(db_project.id)
        fewer, more = db_test_run, db_test_run_running
        fewer.created_at = datetime.now(timezone.utc)
        more.created_at = datetime.now(timezone.utc) - timedelta(days=7)
        test_db.flush()
        unenriched_trace_for_run(test_db, project_id, fewer.id, test_org_id, children=[(10, 5)])
        unenriched_trace_for_run(test_db, project_id, more.id, test_org_id, children=[(900, 100)])

        ordered = self._ordered_ids(test_db, test_org_id, "total_tokens", "desc")

        assert ordered.index(str(more.id)) < ordered.index(str(fewer.id))

    def test_a_run_with_no_traces_sorts_last_either_way(
        self, test_db, test_org_id, three_priced_runs, db_test_configuration, db_user, db_status
    ):
        """nullslast: an unpriced run must not head a 'most expensive first' list."""
        from rhesis.backend.app.models.test_run import TestRun

        untraced = TestRun(
            name="no traces at all",
            user_id=db_user.id,
            organization_id=uuid.UUID(test_org_id),
            status_id=db_status.id,
            test_configuration_id=db_test_configuration.id,
            attributes={},
        )
        test_db.add(untraced)
        test_db.flush()

        descending = self._ordered_ids(test_db, test_org_id, "total_cost_usd", "desc")
        ascending = self._ordered_ids(test_db, test_org_id, "total_cost_usd", "asc")

        assert descending[-1] == str(untraced.id)
        assert ascending[-1] == str(untraced.id)

    def test_the_sort_covers_runs_outside_the_first_page(
        self, test_db, test_org_id, three_priced_runs
    ):
        """The whole point: page one of a cost sort is the top of the org, not of a page.

        The expensive run is the oldest here, so a sort that only reordered the default
        newest-first page would leave it out of a one-row page entirely.
        """
        _, expensive = three_priced_runs

        first_page = get_test_runs(
            test_db,
            skip=0,
            limit=1,
            sort_by="total_cost_usd",
            sort_order="desc",
            organization_id=test_org_id,
        )

        assert [str(run.id) for run in first_page] == [expensive]


@pytest.mark.integration
class TestUnpricedRunsSortConsistently:
    """A run whose traces carry no cost must sort the same way in every cost column.

    cost_usd is read straight off the enrichment blob and is NULL for a trace nothing has
    priced, while the input/output halves go through enriched_cost_expr, which ends at
    zero. Left alone, the same run sorts last by Cost and among the zeros by Input cost --
    two columns on one row disagreeing about whether it is "unknown" or "nothing".
    """

    @pytest.fixture
    def three_runs(
        self,
        test_db,
        db_project,
        test_org_id,
        db_test_run,
        db_test_run_running,
        db_test_configuration,
        db_user,
        db_status,
    ):
        """A priced run, a traced-but-unpriced run, and a run with no traces at all.

        The untraced run is given the lowest possible id on purpose. Ordering falls back
        to id for ties, so while the unpriced run's cost is NULL it lands *below* the
        untraced one -- which is what makes the assertions below fail without the fix
        rather than pass on whichever UUID happened to be generated.
        """
        from rhesis.backend.app.models.test_run import TestRun

        project_id = str(db_project.id)
        unpriced, priced = db_test_run, db_test_run_running

        trace_id = uuid.uuid4().hex
        create_trace_spans(
            test_db,
            [run_root_span(trace_id, project_id, unpriced.id)],
            organization_id=test_org_id,
        )  # deliberately not marked processed: no enrichment blob at all

        trace_for_run(
            test_db,
            project_id,
            priced.id,
            test_org_id,
            model="gpt-4",
            tokens=(100, 50),
            costs=(0.01, 0.005),
        )

        untraced = TestRun(
            id=uuid.UUID(int=0),
            name="no traces at all",
            user_id=db_user.id,
            organization_id=uuid.UUID(test_org_id),
            status_id=db_status.id,
            test_configuration_id=db_test_configuration.id,
            attributes={},
        )
        test_db.add(untraced)
        test_db.flush()
        return str(unpriced.id), str(priced.id), str(untraced.id)

    def _ordered_ids(self, db, org_id, sort_by, sort_order):
        runs = get_test_runs(
            db, skip=0, limit=100, sort_by=sort_by, sort_order=sort_order, organization_id=org_id
        )
        return [str(run.id) for run in runs]

    def test_every_cost_column_agrees_on_where_an_unpriced_run_goes(
        self, test_db, test_org_id, three_runs
    ):
        unpriced, _, _ = three_runs

        positions = {
            field: self._ordered_ids(test_db, test_org_id, field, "desc").index(unpriced)
            for field in ("total_cost_usd", "total_input_cost_usd", "total_output_cost_usd")
        }

        assert len(set(positions.values())) == 1, (
            f"the same run lands in different places per cost column: {positions}"
        )

    def test_a_run_with_traces_outranks_one_with_none(self, test_db, test_org_id, three_runs):
        """Zero is a number; no traces at all is not. The first must sort above it."""
        unpriced, _, untraced = three_runs

        ordered = self._ordered_ids(test_db, test_org_id, "total_cost_usd", "desc")

        assert ordered.index(unpriced) < ordered.index(untraced)


def test_the_per_trace_rollup_scans_the_runs_spans_once(test_db, test_org_id):
    """Raw sums and the enrichment blob come from one pass, not two scans joined.

    Joined, a generic plan estimated one row per side and nested-looped them, re-running
    the whole span scan once per trace: the test runs list took seconds to minutes.
    """
    per_trace = per_trace_usage_subquery(test_db, _span_scope(test_db))
    sql = _compiled(test_db, per_trace)
    # The scope reads trace once; a second scan of it would make it two. The blob is
    # read by primary key, not scanned.
    assert sql.count("FROM trace") - sql.count("FROM trace AS blob_span") == 1


def test_the_per_trace_rollup_reads_one_blob_per_trace(test_db, test_org_id):
    """Aggregating the blob decompresses every span's copy of it to keep one.

    One test runs page held 10,095 copies for 921 traces; that was most of its load time.
    """
    per_trace = per_trace_usage_subquery(test_db, _span_scope(test_db))
    sql = _compiled(test_db, per_trace)
    assert re.search(r"array_agg\([^)]*enriched_data", sql) is None
    assert "blob_span.id = (array_agg(" in sql


def _span_scope(db):
    """The span columns ``refresh_trace_usage`` rolls up, for one made-up trace."""
    return (
        db.query(
            Trace.id, Trace.trace_id, Trace.attributes, Trace.enriched_data, Trace.processed_at
        )
        .filter(Trace.trace_id == uuid.uuid4().hex)
        .subquery()
    )


def _compiled(db, subquery) -> str:
    return str(db.query(subquery).statement.compile(dialect=postgresql.dialect()))


def _live_rollup(db, trace_id):
    """The trace's usage rolled up from its spans right now, for comparison."""
    scope = (
        db.query(
            Trace.id, Trace.trace_id, Trace.attributes, Trace.enriched_data, Trace.processed_at
        )
        .filter(Trace.trace_id == trace_id)
        .subquery()
    )
    per_trace = per_trace_usage_subquery(db, scope)
    row = db.query(
        coalesced_tokens(per_trace),
        coalesced_input_tokens(per_trace),
        coalesced_output_tokens(per_trace),
        per_trace.c.input_cost_usd,
        per_trace.c.output_cost_usd,
        per_trace.c.known_cost_usd,
    ).one()
    total, input_tokens, output_tokens, input_cost, output_cost, known_cost = row
    return (
        int(total or 0),
        int(input_tokens or 0),
        int(output_tokens or 0),
        pytest.approx(float(input_cost or 0)),
        pytest.approx(float(output_cost or 0)),
        None if known_cost is None else pytest.approx(float(known_cost)),
    )


def _stored(db, trace_id):
    row = db.query(TraceUsage).filter(TraceUsage.trace_id == trace_id).one()
    return (
        row.total_tokens,
        row.input_tokens,
        row.output_tokens,
        row.input_cost_usd,
        row.output_cost_usd,
        row.total_cost_usd,
    ), row


@pytest.mark.integration
class TestStoredTraceUsage:
    """The per-trace rows the list reads must say what the spans say."""

    def test_a_priced_trace_matches_its_spans(self, test_db, db_project, test_org_id, db_test_run):
        trace_id = trace_for_run(
            test_db,
            str(db_project.id),
            db_test_run.id,
            test_org_id,
            model="gpt-4",
            tokens=(100, 50),
            costs=(0.01, 0.005),
        )

        figures, row = _stored(test_db, trace_id)

        assert figures == _live_rollup(test_db, trace_id)
        assert row.test_run_id == db_test_run.id
        assert row.models == [["gpt-4", None]]

    def test_an_unenriched_trace_falls_back_to_its_llm_spans(
        self, test_db, db_project, test_org_id, db_test_run
    ):
        trace_id = unenriched_trace_for_run(
            test_db, str(db_project.id), db_test_run.id, test_org_id, children=[(10, 5), (3, 2)]
        )

        figures, row = _stored(test_db, trace_id)

        assert figures == _live_rollup(test_db, trace_id)
        assert (row.total_tokens, row.total_cost_usd) == (20, None)

    def test_a_late_span_refreshes_the_row(self, test_db, db_project, test_org_id, db_test_run):
        project_id = str(db_project.id)
        trace_id = unenriched_trace_for_run(
            test_db, project_id, db_test_run.id, test_org_id, children=[(10, 5)]
        )
        root_span_id = (
            test_db.query(Trace.span_id)
            .filter(Trace.trace_id == trace_id, Trace.parent_span_id.is_(None))
            .scalar()
        )
        create_trace_spans(
            test_db,
            [llm_child_span(trace_id, project_id, root_span_id, tokens=(7, 3))],
            organization_id=test_org_id,
        )

        figures, row = _stored(test_db, trace_id)

        assert figures == _live_rollup(test_db, trace_id)
        assert row.total_tokens == 25

    def test_enrichment_refreshes_the_row(self, test_db, db_project, test_org_id, db_test_run):
        trace_id = unenriched_trace_for_run(
            test_db, str(db_project.id), db_test_run.id, test_org_id, children=[(10, 5)]
        )

        mark_trace_processed(test_db, trace_id, blob("gpt-4", 10, 5, 0.01, 0.005))

        figures, row = _stored(test_db, trace_id)
        assert figures == _live_rollup(test_db, trace_id)
        assert row.total_cost_usd == pytest.approx(0.015)

    def test_a_root_that_arrives_after_its_children_attributes_the_trace(
        self, test_db, db_project, test_org_id, db_test_run
    ):
        """test_run_id rides on the root; a child can be ingested first."""
        project_id = str(db_project.id)
        trace_id = uuid.uuid4().hex
        root = run_root_span(trace_id, project_id, db_test_run.id)
        create_trace_spans(
            test_db,
            [llm_child_span(trace_id, project_id, root.span_id, tokens=(10, 5))],
            organization_id=test_org_id,
        )
        assert _stored(test_db, trace_id)[1].test_run_id is None

        create_trace_spans(test_db, [root], organization_id=test_org_id)

        assert _stored(test_db, trace_id)[1].test_run_id == db_test_run.id

    def test_the_run_rollup_does_not_read_spans(
        self, test_db, db_project, test_org_id, db_test_run
    ):
        trace_for_run(
            test_db,
            str(db_project.id),
            db_test_run.id,
            test_org_id,
            model="gpt-4",
            tokens=(100, 50),
            costs=(0.01, 0.005),
        )
        statements = []

        def record(conn, cursor, statement, *args):
            statements.append(statement)

        engine = test_db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            get_usage_statistics_for_runs(test_db, [db_test_run.id], organization_id=test_org_id)
        finally:
            event.remove(engine, "before_cursor_execute", record)

        assert statements
        assert not [s for s in statements if re.search(r"\bFROM trace\b", s)]


def _bad_tokens_span(trace_id, project_id, parent_span_id):
    """An llm.invoke span whose token count the rollup cannot cast to a number."""
    span = llm_child_span(trace_id, project_id, parent_span_id, tokens=(1, 1))
    span.attributes[AIAttributes.LLM_TOKENS_INPUT] = "not-a-number"
    return span


@pytest.mark.integration
class TestARollupFailureIsContained:
    """A trace the rollup chokes on must not cost the spans, or the other traces."""

    def test_spans_are_stored_when_their_trace_cannot_be_rolled_up(
        self, test_db, db_project, test_org_id, db_test_run
    ):
        project_id = str(db_project.id)
        trace_id = uuid.uuid4().hex
        root = run_root_span(trace_id, project_id, db_test_run.id)

        create_trace_spans(
            test_db,
            [root, _bad_tokens_span(trace_id, project_id, root.span_id)],
            organization_id=test_org_id,
        )

        assert test_db.query(Trace).filter(Trace.trace_id == trace_id).count() == 2
        assert test_db.query(TraceUsage).filter(TraceUsage.trace_id == trace_id).count() == 0

    def test_one_bad_trace_does_not_hold_back_the_batch(
        self, test_db, db_project, test_org_id, db_test_run
    ):
        project_id = str(db_project.id)
        good, bad = uuid.uuid4().hex, uuid.uuid4().hex
        good_root = run_root_span(good, project_id, db_test_run.id)
        bad_root = run_root_span(bad, project_id, db_test_run.id)

        create_trace_spans(
            test_db,
            [
                good_root,
                llm_child_span(good, project_id, good_root.span_id, tokens=(10, 5)),
                bad_root,
                _bad_tokens_span(bad, project_id, bad_root.span_id),
            ],
            organization_id=test_org_id,
        )

        assert _stored(test_db, good)[0][0] == 15
        assert traces_without_usage(test_db, test_org_id, project_id) == [bad]
        assert refresh_trace_usage_isolated(test_db, test_org_id, [good, bad]) == [bad]


@pytest.mark.integration
def test_moving_spans_moves_their_usage(test_db, db_project, test_org_id, db_test_run):
    """A conversation turn filed under the first trace counts there, and only there."""
    project_id = str(db_project.id)
    first = unenriched_trace_for_run(
        test_db, project_id, db_test_run.id, test_org_id, children=[(10, 5)]
    )
    turn = unenriched_trace_for_run(
        test_db, project_id, db_test_run.id, test_org_id, children=[(3, 2)]
    )

    move_spans_to_trace(test_db, turn, first, None, AISpanAttributes.SOURCE_TRACE_ID)

    assert _stored(test_db, first)[0][0] == 20
    assert test_db.query(TraceUsage).filter(TraceUsage.trace_id == turn).count() == 0
