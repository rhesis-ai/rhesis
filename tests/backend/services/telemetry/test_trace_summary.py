"""The trace list's rows, shared by the traces list and a test run's traces."""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from rhesis.backend.app.constants import ENDPOINT_ID_SPAN_ATTRIBUTE
from rhesis.backend.app.services.telemetry.trace_summary import trace_summaries, trace_summary


def _span(conversation_id=None, attributes=None, test_result=None):
    return SimpleNamespace(
        trace_id="t" * 32,
        project_id=uuid.uuid4(),
        environment="production",
        conversation_id=conversation_id,
        attributes=attributes or {},
        start_time=datetime.now(timezone.utc),
        duration_ms=12.0,
        span_name="function.chat",
        status_code="OK",
        test_run_id=None,
        test_result_id=None,
        test_id=None,
        test_result=test_result,
        organization_id=uuid.uuid4(),
        enriched_data=None,
        trace_metrics_status=None,
        execution="ok",
        verdict=None,
        last_annotation=None,
        matches_annotation=False,
        annotations=[],
    )


def _row(trace, first_root=None):
    return SimpleNamespace(
        trace=trace,
        span_count=3,
        total=1,
        tags_count=0,
        comments_count=0,
        llm_tokens=0,
        first_root=first_root,
    )


@pytest.mark.unit
class TestTraceSummary:
    def test_the_conversation_id_comes_from_the_first_root_when_the_listed_one_has_none(self):
        first = _span(conversation_id="conv-1")

        summary = trace_summary(_row(_span(), first_root=first), {})

        assert summary.conversation_id == "conv-1"

    def test_the_endpoint_is_the_one_the_root_names(self):
        endpoint_id = uuid.uuid4()
        root = _span(attributes={ENDPOINT_ID_SPAN_ATTRIBUTE: str(endpoint_id)})

        summary = trace_summary(_row(root, first_root=root), {endpoint_id: "Travel agent"})

        assert summary.endpoint_id == str(endpoint_id)
        assert summary.endpoint_name == "Travel agent"

    def test_an_endpoint_the_caller_cant_see_is_left_out(self):
        root = _span(attributes={ENDPOINT_ID_SPAN_ATTRIBUTE: str(uuid.uuid4())})

        summary = trace_summary(_row(root, first_root=root), {})

        assert summary.endpoint_id is None and summary.endpoint_name is None

    def test_a_test_traces_endpoint_is_the_one_it_ran_against(self):
        tested = SimpleNamespace(id=uuid.uuid4(), name="Support REST")
        result = SimpleNamespace(test_configuration=SimpleNamespace(endpoint=tested))
        root = _span(attributes={ENDPOINT_ID_SPAN_ATTRIBUTE: str(uuid.uuid4())}, test_result=result)

        summary = trace_summary(_row(root, first_root=root), {})

        assert summary.endpoint_name == "Support REST"


@pytest.mark.unit
class TestWaitingForQuiet:
    def test_a_conversation_waiting_to_go_quiet_says_until_when(self):
        """P03: conversation metrics ran 5 minutes after the last turn, and the list showed
        nothing in between."""
        due = datetime(2026, 12, 3, 12, 5, tzinfo=timezone.utc)
        waiting, single = _span(conversation_id="conv-1"), _span()
        single.trace_id = "s" * 32

        with (
            patch(
                "rhesis.backend.app.services.telemetry.trace_summary.endpoint_names",
                return_value={},
            ),
            patch(
                "rhesis.backend.app.services.telemetry.trace_summary.conversation_due_times",
                return_value={waiting.trace_id: due},
            ) as due_times,
        ):
            rows = trace_summaries(None, [_row(waiting), _row(single)])

        [(asked_org, asked_project, asked_trace)] = due_times.call_args.args[0]
        assert asked_trace == waiting.trace_id
        assert [row.conversation_quiet_until for row in rows] == [due, None]
