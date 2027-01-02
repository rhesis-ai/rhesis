"""Declarative registry of what Insights endpoints can query.

Each entity names the view backing it, the dimensions it can be grouped by,
the measures computable over it, and the filters it accepts. query_builder.py
validates every incoming param against this before touching the database, and
GET /insights/schema serves it as-is, so a description written here is what
the Architect and MCP clients read.

A dimension with an `id` column groups by that id and returns both keys in
each row (`topic` and `topic_id`), so two entities sharing a name stay apart.
A row whose dimension is unset (a requirement with no impact or parent) is
kept, with null for both keys, so it still counts.

An entity with a `source` is built per query instead of read from a view. Its
dimensions, filters and date column name source columns as strings, and its
measures take the source's column collection.
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from sqlalchemy import Float, Integer, Numeric, case, cast, func

from rhesis.backend.app.constants import MetricResultSource, OverallTestResult
from rhesis.backend.app.crud.test_trials import extra_metric_results, extra_results
from rhesis.backend.app.models.stats_views import (
    MetricStatsView,
    MetricUnitStatsView,
    TestResultStatsView,
    TestRunStatsView,
    TestStatsView,
)
from rhesis.backend.app.models.tag import Tag, TaggedItem
from rhesis.backend.app.models.test import test_test_set_association
from rhesis.backend.app.services.insights.trace_source import trace_stats

TR = TestResultStatsView
RN = TestRunStatsView
ME = MetricStatsView
MU = MetricUnitStatsView
TS = TestStatsView

PERIOD = "period"
TIME_GRAINS = ("day", "week", "month", "quarter", "year")
DEFAULT_TIME_GRAIN = "month"


@dataclass(frozen=True)
class Dimension:
    name: Any
    description: str
    id: Optional[Any] = None


@dataclass(frozen=True)
class Measure:
    build: Callable[..., Any]
    kind: str  # "count", "rate" (0-100), "score" (0-1), "duration" (ms) or "currency" (USD)
    description: str


@dataclass(frozen=True)
class Filter:
    column: Any
    description: str
    # (db, values) -> query of ids that `column` must be in, for relationships the
    # view can't flatten into a plain column (many-to-many test sets, polymorphic tags).
    subquery: Optional[Callable] = None


@dataclass(frozen=True)
class Entity:
    view: Any
    description: str
    date_column: Any
    dimensions: Dict[str, Dimension]
    measures: Dict[str, Measure]
    filters: Dict[str, Filter]
    # GET /insights/ids only: the column to SELECT DISTINCT, and the
    # (view, 'pass'|'fail') -> predicate behind its outcome param.
    id_column: Any = None
    apply_outcome: Optional[Callable] = None
    # The view's row id, and (db, organization_id) -> query of the rows to leave out, so that
    # a test a run played several times counts once.
    row_id: Any = None
    extra_rows: Optional[Callable] = None
    # (db, start_date, end_date) -> subquery, for an entity no view can express; see the
    # module docstring.
    source: Optional[Callable] = None


def _count():
    return func.count()


def _count_where(condition):
    return lambda: func.count().filter(condition)


def _sum(column):
    # SUM over bigint is numeric, which JSON-encodes as a string.
    return lambda: cast(func.sum(column), Integer)


def _rate(passed, failed):
    """passed / (passed + failed) * 100, or null when both are 0, so a group with
    nothing judged doesn't read as all failed. Callers decide what counts as failed: on
    test results that includes errors, as on the run page; on metric verdicts there
    are no errors to count.

    passed/failed are zero-arg callables so callers can pass either a row count
    (func.count().filter(...)) or a pre-aggregated sum (func.sum(...)).
    """

    def _measure():
        passed_expr = passed()
        failed_expr = failed()
        total = passed_expr + failed_expr
        rate = case((total > 0, passed_expr * 100.0 / total))
        # A bound 100.0 is float8, and Postgres has round(numeric, int) only.
        return cast(func.round(cast(rate, Numeric), 2), Float)

    return _measure


def _score(aggregate, view=ME):
    return lambda: cast(func.round(cast(aggregate(view.score), Numeric), 4), Float)


def _test_set_ids_subquery(db, test_set_ids):
    return db.query(test_test_set_association.c.test_id).filter(
        test_test_set_association.c.test_set_id.in_(test_set_ids)
    )


def _tags_subquery(db, tags):
    return (
        db.query(TaggedItem.entity_id)
        .join(Tag, TaggedItem.tag_id == Tag.id)
        .filter(TaggedItem.entity_type == "Test", Tag.name.in_(tags))
    )


def _overall_result_outcome(view, outcome: str):
    target = OverallTestResult.PASSED if outcome == "pass" else OverallTestResult.FAILED
    return view.result == target


def _metric_success_outcome(view, outcome: str):
    return view.effective_success.is_(outcome == "pass")


def _unit_success_outcome(view, outcome: str):
    return view.is_successful.is_(outcome == "pass")


_SOURCES = ", ".join(source.value for source in MetricResultSource)
_SOURCE_DESCRIPTION = (
    f"Where the result came from, {MetricResultSource.TEST.value} for a test run or "
    f"{MetricResultSource.TRACE.value} for production"
)
_TARGET_DESCRIPTION = (
    "What the metric judged (turn, conversation, run, tool_call, retrieval, model_call, agent "
    "or guardrail)"
)
_NOT_APPLICABLE_DESCRIPTION = (
    "Results with nothing to judge (no matching span, or a rule's data not recorded); "
    "left out of count, passed and failed"
)


def _source_filters(view) -> Dict[str, Filter]:
    return {
        "sources": Filter(view.source, f"Result sources ({_SOURCES})"),
        "targets": Filter(view.target, "Target kinds (turn, tool_call, retrieval...)"),
        "environments": Filter(view.environment, "Environment names (production results)"),
    }


_PASSED = TR.result == OverallTestResult.PASSED
_FAILED = TR.result == OverallTestResult.FAILED
# What a test-level pass rate counts as failed: a fail verdict or an error.
_FAILED_OR_ERRORED = _FAILED | (TR.result == "error")

_IMPACT_DESCRIPTION = (
    "Impact of the requirement the test covers (Safety, Financial...); null when it has none"
)
_PARENT_DESCRIPTION = "Parent of the requirement the test covers; null for a top-level requirement"
_IMPACT_IDS_DESCRIPTION = "Requirement impact IDs (RequirementImpact type lookups)"
_PARENT_IDS_DESCRIPTION = "Parent requirement IDs (tests of their child requirements)"


def _requirement_dimensions(view) -> Dict[str, Dimension]:
    """requirement, impact and requirement_parent, for the views that carry them."""
    return {
        "requirement": Dimension(
            view.requirement_name, "Requirement the test covers", view.requirement_id
        ),
        "impact": Dimension(view.impact_name, _IMPACT_DESCRIPTION, view.impact_id),
        "requirement_parent": Dimension(
            view.requirement_parent_name, _PARENT_DESCRIPTION, view.requirement_parent_id
        ),
    }


def _requirement_filters(view) -> Dict[str, Filter]:
    return {
        "requirement_ids": Filter(view.requirement_id, "Requirement IDs"),
        "impact_ids": Filter(view.impact_id, _IMPACT_IDS_DESCRIPTION),
        "requirement_parent_ids": Filter(view.requirement_parent_id, _PARENT_IDS_DESCRIPTION),
    }


def _trace_rate(c):
    rate = case((func.count() == 0, 0), else_=func.sum(c.error_flag) * 100.0 / func.count())
    return cast(func.round(cast(rate, Numeric), 2), Float)


def _trace_percentile(fraction):
    return lambda c: cast(
        func.round(cast(func.percentile_cont(fraction).within_group(c.duration_ms), Numeric), 2),
        Float,
    )


def _run_duration(aggregate):
    return lambda: cast(func.round(cast(aggregate(RN.duration_ms), Numeric), 0), Float)


def _run_duration_percentile(fraction):
    return _run_duration(lambda column: func.percentile_cont(fraction).within_group(column))


def _trace_round(aggregate, column, places):
    return lambda c: cast(func.round(cast(aggregate(c[column]), Numeric), places), Float)


REGISTRY: Dict[str, Entity] = {
    "test_result": Entity(
        view=TR,
        description=(
            "One row per test and run, also when the run played the test several times: one "
            "failed trial fails it. Use for pass rates and breakdowns of what was run: "
            "per requirement, topic, run, endpoint, over time."
        ),
        date_column=TR.created_at,
        id_column=TR.test_id,
        apply_outcome=_overall_result_outcome,
        row_id=TR.test_result_id,
        extra_rows=extra_results,
        dimensions={
            **_requirement_dimensions(TR),
            "category": Dimension(TR.category_name, "Test category", TR.category_id),
            "topic": Dimension(TR.topic_name, "Test topic", TR.topic_id),
            "test_run": Dimension(TR.test_run_name, "Test run (by name)", TR.test_run_id),
            "test_set": Dimension(TR.test_set_name, "Test set the run executed", TR.test_set_id),
            "endpoint": Dimension(TR.endpoint_name, "Endpoint the run targeted", TR.endpoint_id),
            "executor": Dimension(TR.executor_name, "User who started the run", TR.executor_id),
            "status": Dimension(TR.status_name, "Test result status", TR.result_status_id),
            "priority": Dimension(TR.priority, "Test priority"),
        },
        measures={
            "count": Measure(_count, "count", "Number of test results"),
            "passed": Measure(_count_where(_PASSED), "count", "Results that passed"),
            "failed": Measure(_count_where(_FAILED), "count", "Results that failed"),
            "error_count": Measure(
                _count_where(TR.result == "error"), "count", "Results whose execution errored"
            ),
            "pending_count": Measure(
                _count_where(TR.result.in_(("pending", "cancelled"))),
                "count",
                "Results not run, still running, or cancelled",
            ),
            "pass_rate": Measure(
                _rate(_count_where(_PASSED), _count_where(_FAILED_OR_ERRORED)),
                "rate",
                "passed / (passed + failed + errored) x 100; pending and cancelled excluded",
            ),
        },
        filters={
            **_requirement_filters(TR),
            "category_ids": Filter(TR.category_id, "Category IDs"),
            "topic_ids": Filter(TR.topic_id, "Topic IDs"),
            "test_run_ids": Filter(TR.test_run_id, "Test run IDs"),
            "test_set_ids": Filter(TR.test_set_id, "Test set IDs (the set the run executed)"),
            "endpoint_ids": Filter(TR.endpoint_id, "Endpoint IDs"),
            "executor_ids": Filter(TR.executor_id, "IDs of users who started the run"),
            "status_ids": Filter(TR.result_status_id, "Test result status IDs"),
            "test_ids": Filter(TR.test_id, "Test IDs"),
            "test_type_ids": Filter(TR.test_type_id, "Test type IDs"),
            "user_ids": Filter(TR.test_user_id, "IDs of users who created the test"),
            "assignee_ids": Filter(TR.assignee_id, "Test assignee user IDs"),
            "owner_ids": Filter(TR.owner_id, "Test owner user IDs"),
            "prompt_ids": Filter(TR.prompt_id, "Prompt IDs"),
            "tags": Filter(TR.test_id, "Test tag names", subquery=_tags_subquery),
        },
    ),
    "metric": Entity(
        view=ME,
        description=(
            "One row per metric result, from a test result or from a production turn or "
            "conversation (source). Use for per-metric pass rates and scores, which metrics "
            "fail where, and production versus tests. For which spans a per-span metric "
            "fails on, use metric_unit. A test that a run played several times counts once, and "
            "one failed trial fails the metric."
        ),
        date_column=ME.created_at,
        id_column=ME.test_id,
        apply_outcome=_metric_success_outcome,
        row_id=ME.metric_result_id,
        extra_rows=extra_metric_results,
        dimensions={
            "metric": Dimension(ME.metric_name, "Metric name"),
            **_requirement_dimensions(ME),
            "category": Dimension(ME.category_name, "Test category", ME.category_id),
            "topic": Dimension(ME.topic_name, "Test topic", ME.topic_id),
            "test_run": Dimension(ME.test_run_name, "Test run (by name)", ME.test_run_id),
            "test_set": Dimension(ME.test_set_name, "Test set the run executed", ME.test_set_id),
            "endpoint": Dimension(ME.endpoint_name, "Endpoint the run targeted", ME.endpoint_id),
            "source": Dimension(ME.source, _SOURCE_DESCRIPTION),
            "target": Dimension(ME.target, _TARGET_DESCRIPTION),
        },
        measures={
            "count": Measure(
                _count_where(ME.not_applicable.is_(False)),
                "count",
                "Metric evaluations that applied, errored ones included; not applicable ones "
                "are left out",
            ),
            "not_applicable": Measure(
                _count_where(ME.not_applicable.is_(True)), "count", _NOT_APPLICABLE_DESCRIPTION
            ),
            "passed": Measure(
                _count_where(ME.effective_success.is_(True)), "count", "Evaluations that passed"
            ),
            "failed": Measure(
                _count_where(ME.effective_success.is_(False)), "count", "Evaluations that failed"
            ),
            "error_count": Measure(
                # A reviewer's verdict counts as passed or failed instead.
                _count_where(
                    ME.errored.is_(True)
                    & ME.effective_success.is_(None)
                    & ME.not_applicable.is_(False)
                ),
                "count",
                "Evaluations that errored (a judge timed out...); in count, but neither passed "
                "nor failed",
            ),
            "pass_rate": Measure(
                _rate(
                    _count_where(ME.effective_success.is_(True)),
                    _count_where(ME.effective_success.is_(False)),
                ),
                "rate",
                "passed / (passed + failed) x 100, after human overrides",
            ),
            "avg_score": Measure(_score(func.avg), "score", "Mean numeric score"),
            "min_score": Measure(_score(func.min), "score", "Lowest numeric score"),
            "max_score": Measure(_score(func.max), "score", "Highest numeric score"),
            "automated_passed": Measure(
                _count_where(ME.automated_success.is_(True)),
                "count",
                "Evaluations the metric itself passed, before human overrides",
            ),
            "automated_failed": Measure(
                _count_where(ME.automated_success.is_(False)),
                "count",
                "Evaluations the metric itself failed, before human overrides",
            ),
            "human_annotation_count": Measure(
                _count_where(ME.has_override.is_(True)),
                "count",
                "Evaluations a person overrode",
            ),
        },
        filters={
            "metric_names": Filter(ME.metric_name, "Metric names"),
            **_requirement_filters(ME),
            "category_ids": Filter(ME.category_id, "Category IDs"),
            "topic_ids": Filter(ME.topic_id, "Topic IDs"),
            "test_run_ids": Filter(ME.test_run_id, "Test run IDs"),
            "test_set_ids": Filter(ME.test_set_id, "Test set IDs (the set the run executed)"),
            "endpoint_ids": Filter(ME.endpoint_id, "Endpoint IDs"),
            "test_ids": Filter(ME.test_id, "Test IDs"),
            **_source_filters(ME),
        },
    ),
    "metric_unit": Entity(
        view=MU,
        description=(
            "One row per unit a per-span or per-turn metric judged, such as each tool call, "
            "retrieval, model call, agent run, guardrail check or turn, from test runs and "
            "production. Use it to find which spans fail, for example a tool-call metric by "
            "tool name or a retrieval metric by agent. A metric judged once (conversation, run) "
            "has no units."
        ),
        date_column=MU.occurred_at,
        id_column=MU.test_id,
        apply_outcome=_unit_success_outcome,
        dimensions={
            "metric": Dimension(MU.metric_name, "Metric name"),
            "target": Dimension(MU.target, _TARGET_DESCRIPTION),
            "span_kind": Dimension(
                MU.span_kind, "Kind of the judged span (tool.invoke, retrieval...)"
            ),
            "span_name": Dimension(
                MU.span_name,
                "Name of the judged span, which is its tool, agent or model name when it has one",
            ),
            "agent": Dimension(MU.agent_name, "Innermost agent the span ran inside, if any"),
            "source": Dimension(MU.source, _SOURCE_DESCRIPTION),
            "test_run": Dimension(MU.test_run_name, "Test run (by name)", MU.test_run_id),
            "test_set": Dimension(MU.test_set_name, "Test set the run executed", MU.test_set_id),
            "endpoint": Dimension(MU.endpoint_name, "Endpoint the run targeted", MU.endpoint_id),
            "environment": Dimension(MU.environment, "Environment of a production result"),
        },
        measures={
            "count": Measure(
                _count_where(MU.not_applicable.is_(False)),
                "count",
                "Units judged; not applicable ones are left out",
            ),
            "passed": Measure(
                _count_where(MU.is_successful.is_(True)), "count", "Units that passed"
            ),
            "failed": Measure(
                _count_where(MU.is_successful.is_(False)), "count", "Units that failed"
            ),
            "not_applicable": Measure(
                _count_where(MU.not_applicable.is_(True)), "count", _NOT_APPLICABLE_DESCRIPTION
            ),
            "pass_rate": Measure(
                _rate(
                    _count_where(MU.is_successful.is_(True)),
                    _count_where(MU.is_successful.is_(False)),
                ),
                "rate",
                "passed / (passed + failed) x 100",
            ),
            "avg_score": Measure(_score(func.avg, MU), "score", "Mean numeric score"),
            "min_score": Measure(_score(func.min, MU), "score", "Lowest numeric score"),
            "max_score": Measure(_score(func.max, MU), "score", "Highest numeric score"),
        },
        filters={
            "metric_names": Filter(MU.metric_name, "Metric names"),
            "targets": Filter(MU.target, "Target kinds (tool_call, retrieval, turn...)"),
            "span_kinds": Filter(MU.span_kind, "Span kinds (tool.invoke, retrieval...)"),
            "span_names": Filter(MU.span_name, "Span names, such as tool, agent or model names"),
            "agents": Filter(MU.agent_name, "Names of the agents the spans ran inside"),
            "sources": Filter(MU.source, f"Result sources ({_SOURCES})"),
            "test_run_ids": Filter(MU.test_run_id, "Test run IDs"),
            "test_set_ids": Filter(MU.test_set_id, "Test set IDs (the set the run executed)"),
            "endpoint_ids": Filter(MU.endpoint_id, "Endpoint IDs"),
            "environments": Filter(MU.environment, "Environment names (production results)"),
        },
    ),
    "test_run": Entity(
        view=RN,
        description=(
            "One row per run. Use for run volume, completion and duration: runs per week, per "
            "test set, per endpoint, per executor, and how long they take. For pass rates of "
            "what a run tested, use test_result grouped by test_run."
        ),
        date_column=RN.created_at,
        id_column=RN.test_run_id,
        dimensions={
            "test_set": Dimension(RN.test_set_name, "Test set the run executed", RN.test_set_id),
            "endpoint": Dimension(RN.endpoint_name, "Endpoint the run targeted", RN.endpoint_id),
            "executor": Dimension(RN.executor_name, "User who started the run", RN.user_id),
            "status": Dimension(RN.status_name, "Run status", RN.status_id),
        },
        measures={
            "count": Measure(_count, "count", "Number of runs"),
            "completed": Measure(
                _count_where(RN.result == OverallTestResult.PASSED), "count", "Runs that finished"
            ),
            "failed": Measure(
                _count_where(RN.result == OverallTestResult.FAILED),
                "count",
                "Runs that aborted or errored",
            ),
            "completion_rate": Measure(
                _rate(
                    _count_where(RN.result == OverallTestResult.PASSED),
                    _count_where(RN.result == OverallTestResult.FAILED),
                ),
                "rate",
                "completed / (completed + failed) x 100",
            ),
            # Runs without timing (never started, still running) are left out.
            "avg_duration_ms": Measure(_run_duration(func.avg), "duration", "Mean run duration"),
            "p50_duration_ms": Measure(
                _run_duration_percentile(0.5), "duration", "Median run duration"
            ),
            "p95_duration_ms": Measure(
                _run_duration_percentile(0.95), "duration", "95th percentile run duration"
            ),
            "max_duration_ms": Measure(_run_duration(func.max), "duration", "Longest run"),
        },
        filters={
            "test_run_ids": Filter(RN.test_run_id, "Test run IDs"),
            "test_set_ids": Filter(RN.test_set_id, "Test set IDs"),
            "endpoint_ids": Filter(RN.endpoint_id, "Endpoint IDs"),
            "executor_ids": Filter(RN.user_id, "IDs of users who started the run"),
            "status_ids": Filter(RN.status_id, "Run status IDs"),
        },
    ),
    "test": Entity(
        # One row per test (not per result), so counts include tests that never ran --
        # test_result and metric are structurally blind to a test until it has a result.
        view=TS,
        description=(
            "One row per test, including tests that never ran. Use for test inventory: "
            "coverage per requirement or topic, and tests that have never run."
        ),
        date_column=TS.created_at,
        id_column=TS.test_id,
        dimensions={
            **_requirement_dimensions(TS),
            "category": Dimension(TS.category_name, "Test category", TS.category_id),
            "topic": Dimension(TS.topic_name, "Test topic", TS.topic_id),
            "priority": Dimension(TS.priority, "Test priority"),
            "is_unrun": Dimension(TS.is_unrun, "True for tests with no results yet"),
        },
        measures={
            "count": Measure(_count, "count", "Number of tests"),
            "unrun_count": Measure(
                _count_where(TS.is_unrun.is_(True)), "count", "Tests with no results yet"
            ),
            "run_count": Measure(_sum(TS.run_count), "count", "Results across these tests"),
            "passed": Measure(_sum(TS.passed_count), "count", "Results that passed"),
            "failed": Measure(_sum(TS.failed_count), "count", "Results that failed"),
            "error_count": Measure(
                _sum(TS.error_count), "count", "Results whose execution errored"
            ),
            "pass_rate": Measure(
                _rate(
                    _sum(TS.passed_count),
                    lambda: _sum(TS.failed_count)() + _sum(TS.error_count)(),
                ),
                "rate",
                "passed / (passed + failed + errored) x 100 across these tests' results",
            ),
        },
        filters={
            **_requirement_filters(TS),
            "category_ids": Filter(TS.category_id, "Category IDs"),
            "topic_ids": Filter(TS.topic_id, "Topic IDs"),
            "status_ids": Filter(TS.test_status_id, "Test status IDs"),
            "test_ids": Filter(TS.test_id, "Test IDs"),
            "test_type_ids": Filter(TS.test_type_id, "Test type IDs"),
            "user_ids": Filter(TS.test_user_id, "IDs of users who created the test"),
            "assignee_ids": Filter(TS.assignee_id, "Test assignee user IDs"),
            "owner_ids": Filter(TS.owner_id, "Test owner user IDs"),
            "prompt_ids": Filter(TS.prompt_id, "Prompt IDs"),
            "test_set_ids": Filter(
                TS.test_id,
                "Test set IDs (tests that belong to the set)",
                subquery=_test_set_ids_subquery,
            ),
            "tags": Filter(TS.test_id, "Test tag names", subquery=_tags_subquery),
        },
    ),
    "trace": Entity(
        view=None,
        source=trace_stats,
        description=(
            "One row per trace (an LLM application request). Use for latency, token and cost "
            "questions: p95 latency per endpoint, cost per day, error rate by operation. Only "
            "test-run traces have a test_run and endpoint."
        ),
        date_column="start_time",
        dimensions={
            "environment": Dimension("environment", "Environment the trace was sent from"),
            "operation": Dimension("operation", "Name of the trace's root span"),
            "test_run": Dimension("test_run_name", "Test run that produced it", "test_run_id"),
            "endpoint": Dimension("endpoint_name", "Endpoint the test run targeted", "endpoint_id"),
            "has_error": Dimension("has_error", "True when any span in the trace errored"),
        },
        measures={
            "count": Measure(lambda c: func.count(), "count", "Number of traces"),
            "error_count": Measure(
                lambda c: cast(func.sum(c.error_flag), Integer),
                "count",
                "Traces with an errored span",
            ),
            "error_rate": Measure(_trace_rate, "rate", "Errored traces / all traces x 100"),
            "avg_duration_ms": Measure(
                _trace_round(func.avg, "duration_ms", 2), "duration", "Mean root-span duration"
            ),
            "p50_duration_ms": Measure(_trace_percentile(0.5), "duration", "Median duration"),
            "p95_duration_ms": Measure(
                _trace_percentile(0.95), "duration", "95th percentile duration"
            ),
            "p99_duration_ms": Measure(
                _trace_percentile(0.99), "duration", "99th percentile duration"
            ),
            "tokens": Measure(
                lambda c: cast(func.sum(c.tokens), Integer), "count", "Tokens across LLM calls"
            ),
            "input_tokens": Measure(
                lambda c: cast(func.sum(c.input_tokens), Integer), "count", "Input tokens"
            ),
            "output_tokens": Measure(
                lambda c: cast(func.sum(c.output_tokens), Integer), "count", "Output tokens"
            ),
            "cost_usd": Measure(
                _trace_round(func.sum, "cost_usd", 6), "currency", "Total LLM cost in USD"
            ),
            "avg_cost_usd": Measure(
                _trace_round(func.avg, "cost_usd", 6), "currency", "Mean LLM cost per trace in USD"
            ),
        },
        filters={
            "test_run_ids": Filter("test_run_id", "Test run IDs"),
            "endpoint_ids": Filter("endpoint_id", "Endpoint IDs (test-run traces only)"),
            "environments": Filter("environment", "Environment names"),
        },
    ),
}


_PERIOD_DESCRIPTION = "Start date of the time bucket (UTC); size set by time_grain"


def describe() -> Dict[str, Any]:
    """The registry as plain data, for GET /insights/schema."""
    return {
        "time_grains": list(TIME_GRAINS),
        "entities": {
            name: {
                "description": entity.description,
                "dimensions": {
                    PERIOD: {"description": _PERIOD_DESCRIPTION, "has_id": False},
                    **{
                        dim: {"description": d.description, "has_id": d.id is not None}
                        for dim, d in entity.dimensions.items()
                    },
                },
                "measures": {
                    m: {"description": measure.description, "kind": measure.kind}
                    for m, measure in entity.measures.items()
                },
                "filters": {f: flt.description for f, flt in entity.filters.items()},
            }
            for name, entity in REGISTRY.items()
        },
    }
