"""Stored metric results as a trace and a test result carry them, and the insights request
that counts them by span."""

import os
from unittest.mock import MagicMock, patch

from rhesis.sdk.config import DEFAULT_API_TIMEOUT, backend_headers
from rhesis.sdk.entities import (
    Insights,
    ResultLevel,
    ResultSource,
    ResultVerdict,
    StoredMetricResult,
    StoredMetricResults,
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
            "metric_results": [_row("metric", "Fluency", is_successful=False, target="turn")],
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
    "trace_results": [_row("metric", "Refunds", is_successful=False, target="tool_call")],
    "span_verdicts": {ROOT: "fail", REFUND: "fail", LOOKUP: "pass"},
}


def _trace(payload=DETAIL):
    trace = Trace.model_validate(payload)
    trace._detail_loaded = True
    return trace


class TestReading:
    def test_a_row_keeps_the_api_names(self):
        [_, _, refund, *_] = _trace().metric_results

        assert isinstance(refund, StoredMetricResult)
        assert (refund.metric_name, refund.level, refund.source) == (
            "Refunds",
            ResultLevel.UNIT,
            ResultSource.TRACE,
        )
        assert (refund.unit_span_id, refund.span_kind, refund.agent_name) == (
            REFUND,
            "tool.invoke",
            "billing",
        )
        assert (refund.measured, refund.expected, refund.is_successful) == (4200, 3000, False)

    def test_the_whole_traces_rows_come_first(self):
        trace = _trace()

        assert [row.metric_name for row in trace.trace_results] == ["Refunds"]
        assert trace.metric_results[0].level == ResultLevel.METRIC

    def test_the_verdict_comes_from_the_fields(self):
        rows = _trace().metric_results
        disagreeing = StoredMetricResult.model_validate(
            _row("metric", "m", is_successful=True, verdict="fail")
        )

        assert [row.verdict for row in rows] == [
            ResultVerdict.FAIL,
            ResultVerdict.FAIL,
            ResultVerdict.FAIL,
            ResultVerdict.NOT_APPLICABLE,
            ResultVerdict.PASS,
        ]
        assert disagreeing.verdict == ResultVerdict.PASS
        inconclusive = StoredMetricResult(level="metric", metric_name="m")
        assert inconclusive.verdict == ResultVerdict.INCONCLUSIVE

    def test_a_turn_unit_knows_its_turn(self):
        turn = StoredMetricResult.model_validate(
            _row("unit", "Fluency", target="turn", unit_index=2, is_successful=True)
        )
        span = StoredMetricResult.model_validate(_unit(REFUND, True, unit_index=2))

        assert (turn.turn, span.turn) == (2, None)

    def test_span_verdicts_come_with_the_trace(self):
        assert _trace().span_verdicts == {
            ROOT: ResultVerdict.FAIL,
            REFUND: ResultVerdict.FAIL,
            LOOKUP: ResultVerdict.PASS,
        }

    def test_values_from_a_newer_platform_keep_their_text(self):
        newer = {
            **DETAIL,
            "root_spans": [
                {
                    "span_id": ROOT,
                    "metric_results": [{**_row("cluster", "m"), "source": "simulation"}],
                    "children": [],
                }
            ],
            "span_verdicts": {ROOT: "flaky"},
        }

        trace = _trace(newer)

        [row] = trace.root_spans[0].metric_results
        assert (row.level, row.source) == ("cluster", "simulation")
        assert trace.span_verdicts == {ROOT: "flaky"}
        assert trace.metric_results.units() == []

    def test_an_older_response_reads_as_no_results(self):
        old = {"trace_id": "t" * 32, "root_spans": [{"span_id": ROOT, "children": []}]}

        trace = _trace(old)

        assert trace.metric_results == [] and isinstance(trace.metric_results, StoredMetricResults)
        assert trace.span_verdicts == {} and trace.trace_results == []
        assert TestResult.model_validate({"id": "r"}).metric_results == []

    @patch("rhesis.sdk.entities.trace.APIClient")
    def test_a_listed_trace_reads_its_detail_for_them(self, client):
        client.return_value.send_request.return_value = DETAIL
        trace = Trace.model_validate({"trace_id": "t" * 32, "project_id": "p"})

        assert trace.span_verdicts[REFUND] == ResultVerdict.FAIL
        assert len(trace.metric_results) == 5
        client.return_value.send_request.assert_called_once()

    def test_a_test_result_reads_its_rows_and_trace(self):
        result = TestResult.model_validate(
            {
                "id": "r",
                "trace_id": "t" * 32,
                "project_id": "p",
                "metric_results": [_unit(REFUND, False)],
            }
        )

        assert result.trace_id == "t" * 32
        # Reading the trace needs its project.
        assert result.project_id == "p"
        assert isinstance(result.metric_results, StoredMetricResults)
        assert result.metric_results.failing().by_span() == {REFUND: result.metric_results}


class TestHelpers:
    def test_failing_leaves_out_not_applicable_and_inconclusive(self):
        rows = _trace().metric_results.failing()

        assert [(row.metric_name, row.level) for row in rows] == [
            ("Refunds", ResultLevel.METRIC),
            ("Fluency", ResultLevel.METRIC),
            ("Refunds", ResultLevel.UNIT),
        ]

    def test_by_span_groups_the_units_only(self):
        spans = _trace().metric_results.by_span()

        assert list(spans) == [REFUND, LOOKUP]
        assert [row.metric_name for row in spans[LOOKUP]] == ["Refunds", "Other"]
        assert all(isinstance(rows, StoredMetricResults) for rows in spans.values())

    def test_by_span_drops_units_without_a_span(self):
        rows = StoredMetricResults([StoredMetricResult(level="unit", metric_name="m")])

        assert rows.by_span() == {}

    def test_the_failing_spans_in_one_line(self):
        assert list(_trace().metric_results.failing().by_span()) == [REFUND]

    def test_slices_and_sums_keep_the_helpers(self):
        rows = _trace().metric_results

        assert isinstance(rows[1:], StoredMetricResults)
        assert isinstance(rows[:1] + rows[1:], StoredMetricResults)
        assert (rows[:2] + rows[2:]).failing() == rows.failing()
        assert isinstance(rows[0], StoredMetricResult)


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
