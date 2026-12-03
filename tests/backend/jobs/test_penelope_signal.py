"""Unit tests for _signal_conversation_complete in the test runner."""

from unittest.mock import patch

import pytest

from rhesis.backend.jobs.execution.executors.runners import _signal_conversation_complete

PROJECT_ID = "project-uuid-1"
ORG_ID = "org-uuid-1"
TRACE_ID = "trace-uuid-abc"
SIGNAL = "rhesis.backend.app.services.telemetry.trace_metrics_cache.signal_conversation_complete"


@pytest.mark.unit
class TestSignalConversationComplete:
    def test_signals_the_outputs_trace(self):
        with patch(SIGNAL) as mock_signal:
            _signal_conversation_complete({"trace_id": TRACE_ID}, PROJECT_ID, ORG_ID)

        mock_signal.assert_called_once_with(TRACE_ID, PROJECT_ID, ORG_ID)

    @pytest.mark.parametrize("output", [{}, {"trace_id": None}, {"trace_id": ""}])
    def test_does_nothing_without_a_trace_id(self, output):
        with patch(SIGNAL) as mock_signal:
            _signal_conversation_complete(output, PROJECT_ID, ORG_ID)

        mock_signal.assert_not_called()

    def test_catches_exceptions_without_propagating(self):
        with patch(SIGNAL, side_effect=RuntimeError("redis down")):
            _signal_conversation_complete({"trace_id": TRACE_ID}, PROJECT_ID, ORG_ID)
