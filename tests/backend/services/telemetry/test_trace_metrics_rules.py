"""A project's production rules: which of its traces its trace metrics evaluate.

A trace from a test run is left to the run, a sampling rate keeps the same share of traces
every time it is asked, and a filter keeps the turns whose root span meets its conditions.
"""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from rhesis.telemetry.schemas import SpanKind, StatusCode

from rhesis.backend.app.crud.telemetry import create_trace_spans
from rhesis.backend.app.schemas.project import Project, ProjectCreate, ProjectUpdate
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.telemetry.trace_metrics_config import (
    evaluates,
    meeting_filter,
    produced_by_test_run,
    sampled,
)

ON = {"metric_ids": ["m1"]}


@pytest.mark.unit
class TestSampling:
    def test_the_same_trace_gets_the_same_answer(self):
        config = {**ON, "sampling_rate": 0.5}
        trace_ids = [uuid.uuid4().hex for _ in range(50)]
        assert [sampled(config, t) for t in trace_ids] == [sampled(config, t) for t in trace_ids]

    def test_keeps_about_the_rate(self):
        config = {**ON, "sampling_rate": 0.25}
        kept = sum(sampled(config, uuid.uuid4().hex) for _ in range(4000))
        assert 800 < kept < 1200

    @pytest.mark.parametrize("rate, kept", [(0, False), (0.0, False), (1, True), (None, True)])
    def test_the_ends(self, rate, kept):
        config = ON if rate is None else {**ON, "sampling_rate": rate}
        assert sampled(config, uuid.uuid4().hex) is kept

    def test_evaluation_off_evaluates_nothing(self):
        assert not evaluates({**ON, "enabled": False}, "t1")
        assert not evaluates(None, "t1")


@pytest.mark.unit
@pytest.mark.parametrize(
    "links, from_run",
    [((None, None), False), (("run", None), True), ((None, "result"), True)],
)
def test_produced_by_test_run(links, from_run):
    span = SimpleNamespace(test_run_id=links[0], test_result_id=links[1])
    assert produced_by_test_run(span) is from_run


@pytest.mark.unit
class TestTheSettingIsChecked:
    def test_accepts_a_rate_and_a_filter(self):
        condition = {"field": "name", "op": "==", "value": "x"}
        rules = {**ON, "sampling_rate": 0.1, "filter": [condition]}
        assert ProjectUpdate(attributes={"trace_metrics": rules}).attributes["trace_metrics"]

    def test_creating_is_checked_too(self):
        with pytest.raises(ValidationError):
            ProjectCreate(name="p", attributes={"trace_metrics": {**ON, "sampling_rate": 2}})

    def test_reading_a_stored_setting_is_not(self):
        project = Project(
            id=uuid.uuid4(), name="p", attributes={"trace_metrics": {"sampling_rate": "0.5"}}
        )
        assert project.attributes["trace_metrics"]["sampling_rate"] == "0.5"

    def test_a_list_of_metric_ids_still_reads(self):
        ProjectUpdate(attributes={"trace_metrics": ["m1"]})

    @pytest.mark.parametrize(
        "rules",
        [
            {"sampling_rate": 1.5},
            {"sampling_rate": -0.1},
            {"sampling_rate": "half"},
            {"sampling_rate": True},
            {"filter": "name == x"},
            {"filter": [{"field": "name", "op": "like", "value": "x"}]},
            {"filter": [{"field": "", "op": "exists"}]},
        ],
    )
    def test_refuses_what_evaluation_cannot_follow(self, rules):
        with pytest.raises(ValidationError):
            ProjectUpdate(attributes={"trace_metrics": {**ON, **rules}})


def _root(project_id: str, name: str, attributes: dict) -> OTELSpanCreate:
    now = datetime.now(timezone.utc)
    return OTELSpanCreate(
        trace_id=uuid.uuid4().hex,
        span_id=uuid.uuid4().hex[:16],
        project_id=project_id,
        environment="production",
        span_name=name,
        span_kind=SpanKind.INTERNAL,
        start_time=now,
        end_time=now,
        status_code=StatusCode.OK,
        attributes=attributes,
    )


class TestFilter:
    @pytest.fixture
    def roots(self, test_db, db_project, test_org_id):
        project_id = str(db_project.id)
        spans = [
            _root(project_id, "function.chat", {"customer.tier": "gold"}),
            _root(project_id, "function.chat", {"customer.tier": "silver"}),
            _root(project_id, "function.health", {}),
        ]
        return create_trace_spans(test_db, spans, organization_id=test_org_id)

    def test_keeps_the_roots_meeting_every_condition(self, test_db, roots):
        rules = {
            **ON,
            "filter": [
                {"field": "span_name", "op": "==", "value": "function.chat"},
                {"field": "customer.tier", "op": "!=", "value": "silver"},
            ],
        }
        kept = meeting_filter(test_db, rules, roots)
        assert [span.attributes for span in kept] == [{"customer.tier": "gold"}]

    def test_without_a_filter_keeps_them_all(self, test_db, roots):
        assert meeting_filter(test_db, ON, roots) == roots

    def test_a_filter_that_cannot_be_read_keeps_them_all(self, test_db, roots):
        rules = {**ON, "filter": [{"field": "name", "op": "like", "value": "x"}]}
        assert meeting_filter(test_db, rules, roots) == roots
