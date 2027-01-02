"""A saved conversation is announced, so its trace metrics run without waiting for silence."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.batch.persist import (
    persist_result,
    signal_conversation_complete_for,
)
from tests.backend.jobs.execution_doubles import (
    CONVERSATION,
    TEST_ID,
    make_context,
    multi_turn_test,
)

pytestmark = pytest.mark.unit

TURNS = [SimpleNamespace(trace_id="trace-1"), SimpleNamespace(trace_id="trace-1")]


@pytest.fixture
def signal():
    with patch(
        "rhesis.backend.app.services.telemetry.trace_metrics_cache.signal_conversation_complete"
    ) as sent:
        yield sent


def test_the_conversations_trace_is_signalled_once(signal):
    signal_conversation_complete_for(make_context(), TURNS)

    signal.assert_called_once_with("trace-1", "project-1", "org-1")


@pytest.mark.parametrize(
    "project_id, trace_id", [(None, "trace-1"), ("project-1", None)], ids=["project", "trace"]
)
def test_nothing_is_signalled_without_a_project_or_a_trace(signal, project_id, trace_id):
    ctx = make_context(endpoint=SimpleNamespace(project_id=project_id))
    signal_conversation_complete_for(ctx, [SimpleNamespace(trace_id=trace_id)])

    signal.assert_not_called()


def test_a_failed_signal_does_not_fail_the_saved_test(signal):
    signal.side_effect = RuntimeError("redis down")

    signal_conversation_complete_for(make_context(), TURNS)

    signal.assert_called_once()


@pytest.mark.parametrize(
    "multi_turn, traces, signalled",
    [(True, TURNS, True), (True, [], False), (False, TURNS, False)],
    ids=["conversation", "conversation without traces", "single-turn"],
)
def test_only_a_saved_conversation_with_traces_is_signalled(signal, multi_turn, traces, signalled):
    db = MagicMock()
    signal.side_effect = lambda *_: db.commit.assert_called_once()
    with (
        patch("rhesis.backend.app.services.invokers.tracing.persist_deferred_traces"),
        patch("rhesis.backend.jobs.execution.executors.results.create_test_result_record"),
        patch("rhesis.backend.jobs.execution.batch.persist.tick_progress"),
    ):
        persist_result(
            make_context(),
            TEST_ID,
            multi_turn_test(),
            dict(CONVERSATION),
            {},
            traces,
            1.0,
            multi_turn,
            db=db,
        )

    assert signal.called is signalled
