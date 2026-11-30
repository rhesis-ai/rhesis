"""The spans a judge reading the trace cited: kept in the JSONB entry and on both kinds of row."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.schemas.metric_result import MetricResultRead
from rhesis.backend.app.services.metric_results import (
    Subject,
    _cite,
    build_rows,
    store_trace_rows,
)
from rhesis.backend.metrics.strategies.connector import _TARGET_DETAIL_KEYS
from rhesis.backend.metrics.strategies.local import _extract_extra_details
from rhesis.sdk.metrics.targets import ResultKey
from tests.backend.services.test_metric_results import _store_trace

CITED = [{"index": 3, "span_id": "a" * 16, "kind": "tool.invoke", "name": "lookup_order"}]
REPORTED = [{"index": 5, "span_id": None, "kind": "tool.invoke", "name": "issue_refund"}]
ENTRY = {
    "is_successful": False,
    "score": 0.2,
    "reason": "Refund before lookup.",
    "target": "run",
    "relevant_spans": CITED + REPORTED,
}
PER_UNIT = {
    "is_successful": True,
    "target": "tool_call",
    "spans": [
        {
            "span_id": "a" * 16,
            "kind": "tool.invoke",
            "is_successful": True,
            "relevant_spans": CITED,
        },
        {"span_id": "b" * 16, "kind": "tool.invoke", "is_successful": True},
    ],
}


def _subject():
    return Subject(
        key=SubjectKey.for_test_result(uuid4()),
        organization_id=uuid4(),
        project_id=uuid4(),
        occurred_at=datetime.now(timezone.utc),
    )


@pytest.mark.unit
class TestStoredDetails:
    def test_the_jsonb_entry_keeps_the_citations(self):
        details = {**ENTRY, "prompt": "never stored"}

        assert _extract_extra_details(details)["relevant_spans"] == CITED + REPORTED
        assert ResultKey.RELEVANT_SPANS in _TARGET_DETAIL_KEYS


@pytest.mark.unit
class TestRows:
    def test_a_metric_row_carries_its_citations(self):
        [row] = build_rows(_subject(), {"Trajectory": ENTRY}, {}, {})

        assert row["relevant_spans"] == CITED + REPORTED

    def test_unit_rows_carry_their_own(self):
        metric, cited, plain = build_rows(_subject(), {"m": PER_UNIT}, {}, {})

        assert metric["relevant_spans"] is None
        assert cited["relevant_spans"] == CITED
        assert plain["relevant_spans"] is None

    def test_malformed_citations_are_dropped(self):
        entry = {**ENTRY, "relevant_spans": [3, {"index": "3"}, {"index": True}, *CITED]}
        [row] = build_rows(_subject(), {"m": entry}, {}, {})
        [empty] = build_rows(_subject(), {"m": {**ENTRY, "relevant_spans": "3"}}, {}, {})

        assert row["relevant_spans"] == CITED
        assert empty["relevant_spans"] is None


@pytest.mark.integration
def test_production_rows_store_and_read_back_the_citations(test_db, test_organization, db_project):
    trace_id, (root, _) = _store_trace(test_db, str(test_organization.id), str(db_project.id))

    store_trace_rows(test_db, root, None, {"Trajectory": ENTRY}, [])

    test_db.expire_all()
    [row] = test_db.query(models.MetricResult).filter_by(trace_id=trace_id).all()
    read = MetricResultRead.model_validate(row)
    assert [span.index for span in read.relevant_spans] == [3, 5]
    assert read.relevant_spans[1].span_id is None


def _read(metric_id, verdict_passed):
    return MetricResultRead(
        id=uuid4(),
        source="trace",
        level="metric",
        metric_id=metric_id,
        metric_name="Policy",
        is_successful=verdict_passed,
        occurred_at=datetime.now(timezone.utc),
        relevant_spans=CITED,
    )


@pytest.mark.unit
def test_metrics_sharing_a_name_are_cited_apart():
    first, second = uuid4(), uuid4()
    citations = {}

    for result in (_read(first, True), _read(second, False), _read(first, True)):
        _cite(citations, result)

    assert [(c.metric_id, c.verdict) for c in citations["a" * 16]] == [
        (first, "pass"),
        (second, "fail"),
    ]
