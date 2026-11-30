"""Stored metric results as a trace and a test result carry them, and the insights request
that counts them by span."""

import os
from unittest.mock import MagicMock, patch

from rhesis.sdk.config import DEFAULT_API_TIMEOUT, backend_headers
from rhesis.sdk.entities import (
    Insights,
    MetricResult,
    MetricResults,
    ResultLevel,
    ResultSource,
    ResultVerdict,
    TestResult,
    Trace,
)

os.environ["RHESIS_BASE_URL"] = "http://test:8000"

ROOT, REFUND, LOOKUP = "1" * 16, "a" * 16, "b" * 16


def _row(level, metric, **values):
    return {
        "id": f"{metric}-{level}-{values.get('unit_span_id', '')}",
        "source": "trace",
        "level": level,
        "metric_name": metric,
        "metric_id": None,
        "occurred_at": "2026-11-30T12:00:00Z",
        **values,
    }


def _unit(span_id, passed, **values):
    return _row(
        "unit",
        "Refunds",
        unit_span_id=span_id,
        span_name="issue_refund",
        span_kind="tool.invoke",
        agent_name="billing",
        is_successful=passed,
        target="tool_call",
        **values,
    )


DETAIL = {
    "trace_id": "t" * 32,
    "project_id": "p",
    "root_spans": [
        {
            "span_id": ROOT,
            "metric_results": [_row("metric", "Refunds", is_successful=False)],
            "children": [
                {
                    "span_id": REFUND,
                    "metric_results": [
                        _unit(REFUND, False, measured=4200, expected=3000, verdict="fail")
                    ],
                },
                {
                    "span_id": LOOKUP,
                    "metric_results": [
                        _unit(LOOKUP, None, not_applicable=True),
                        _row("unit", "Other", unit_span_id=LOOKUP, is_successful=True),
                    ],
                },
            ],
        }
    ],
    "span_verdicts": {ROOT: "fail", REFUND: "fail", LOOKUP: "pass"},
}


def _trace(payload=DETAIL):
    trace = Trace.model_validate(payload)
    trace._detail_loaded = True
    return trace


class TestReading:
    def test_a_row_reads_the_api_names(self):
        [_, refund, *_] = _trace().metric_results

        assert isinstance(refund, MetricResult)
        assert (refund.metric, refund.level, refund.source) == (
            "Refunds",
            ResultLevel.UNIT,
            ResultSource.TRACE,
        )
        assert (refund.span_id, refund.kind, refund.agent) == (REFUND, "tool.invoke", "billing")
        assert (refund.measured, refund.expected, refund.verdict) == (4200, 3000, "fail")

    def test_the_verdict_is_derived_when_the_response_has_none(self):
        rows = _trace().metric_results

        assert [row.verdict for row in rows] == [
            ResultVerdict.FAIL,
            ResultVerdict.FAIL,
            ResultVerdict.NOT_APPLICABLE,
            ResultVerdict.PASS,
        ]
        assert MetricResult(level="metric", metric="m").verdict is ResultVerdict.INCONCLUSIVE

    def test_a_turn_unit_knows_its_turn(self):
        turn = MetricResult.model_validate(
            _row("unit", "Fluency", target="turn", unit_index=2, is_successful=True)
        )
        span = MetricResult.model_validate(_unit(REFUND, True, unit_index=2))

        assert (turn.turn, span.turn) == (2, None)

    def test_span_verdicts_come_with_the_trace(self):
        assert _trace().span_verdicts == {
            ROOT: ResultVerdict.FAIL,
            REFUND: ResultVerdict.FAIL,
            LOOKUP: ResultVerdict.PASS,
        }

    def test_an_older_response_reads_as_no_results(self):
        old = {"trace_id": "t" * 32, "root_spans": [{"span_id": ROOT, "children": []}]}

        trace = _trace(old)

        assert trace.metric_results == [] and isinstance(trace.metric_results, MetricResults)
        assert trace.span_verdicts == {}
        assert TestResult.model_validate({"id": "r"}).metric_results == []

    @patch("rhesis.sdk.entities.trace.APIClient")
    def test_a_listed_trace_reads_its_detail_for_them(self, client):
        client.return_value.send_request.return_value = DETAIL
        trace = Trace.model_validate({"trace_id": "t" * 32, "project_id": "p"})

        assert len(trace.metric_results) == 4
        client.return_value.send_request.assert_called_once()

    def test_a_test_result_reads_its_rows_and_trace(self):
        result = TestResult.model_validate(
            {"id": "r", "trace_id": "t" * 32, "metric_results": [_unit(REFUND, False)]}
        )

        assert result.trace_id == "t" * 32
        assert isinstance(result.metric_results, MetricResults)
        assert result.metric_results.failing().by_span() == {REFUND: result.metric_results}


class TestHelpers:
    def test_failing_leaves_out_not_applicable_and_inconclusive(self):
        rows = _trace().metric_results.failing()

        assert [(row.metric, row.level) for row in rows] == [
            ("Refunds", ResultLevel.METRIC),
            ("Refunds", ResultLevel.UNIT),
        ]

    def test_by_span_groups_the_units_only(self):
        spans = _trace().metric_results.by_span()

        assert list(spans) == [REFUND, LOOKUP]
        assert [row.metric for row in spans[LOOKUP]] == ["Refunds", "Other"]
        assert all(isinstance(rows, MetricResults) for rows in spans.values())

    def test_the_failing_spans_in_one_line(self):
        assert list(_trace().metric_results.failing().by_span()) == [REFUND]


@patch("requests.request")
def test_insights_counts_failing_tool_calls_by_tool(mock_request):
    response = MagicMock()
    response.json.return_value = {
        "entity": "metric_unit",
        "dimensions": ["span_name"],
        "measures": ["count", "failed"],
        "rows": [{"span_name": "issue_refund", "count": 9, "failed": 7}],
    }
    mock_request.return_value = response

    result = Insights(
        entity="metric_unit",
        group_by=["span_name"],
        measures=["count", "failed"],
        filters={"targets": ["tool_call"], "sources": ["trace"]},
    ).get()

    mock_request.assert_called_once_with(
        method="GET",
        url="http://test:8000/insights",
        headers={**backend_headers("rh-test-token"), "Content-Type": "application/json"},
        json=None,
        params={
            "entity": "metric_unit",
            "targets": ["tool_call"],
            "sources": ["trace"],
            "group_by": ["span_name"],
            "measures": ["count", "failed"],
        },
        timeout=DEFAULT_API_TIMEOUT,
    )
    assert result.rows[0]["failed"] == 7
