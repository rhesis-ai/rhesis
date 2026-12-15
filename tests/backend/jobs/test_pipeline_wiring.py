"""Pipeline wiring: which tests a run sends, and how a run reads that it is a re-score."""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest


class TestOrchestrationPassthrough:
    """Tests that execute_test_cases passes params to execution strategies."""

    def test_explorer_topic_markers_and_empty_tests_are_not_run(self):
        """Markers hold the explorer's tree and empty tests have nothing to send."""
        marker = MagicMock(test_metadata={"label": "topic_marker"}, has_nothing_to_send=False)
        empty = MagicMock(test_metadata=None, has_nothing_to_send=True)
        real = MagicMock(test_metadata={"label": "pass"}, has_nothing_to_send=False)

        with (
            patch("rhesis.backend.jobs.execution.orchestration.get_test_set"),
            patch(
                "rhesis.backend.jobs.execution.orchestration.filter_tests_by_tags",
                return_value=[marker, empty, real],
            ),
            patch("rhesis.backend.jobs.execution.orchestration.only_test_ids", return_value=None),
            patch(
                "rhesis.backend.jobs.execution.orchestration.get_execution_mode",
            ) as mock_mode,
            patch(
                "rhesis.backend.jobs.execution.orchestration.execute_tests_as_batch",
                return_value={"total_tests": 1},
            ) as mock_batch,
        ):
            from rhesis.backend.jobs.enums import ExecutionMode
            from rhesis.backend.jobs.execution.orchestration import execute_test_cases

            mock_mode.return_value = ExecutionMode.PARALLEL
            execute_test_cases(session=MagicMock(), test_run=MagicMock(run_config={}))

        assert mock_batch.call_args.args[2] == [real]

    def test_empty_test_set_raises_execution_error(self):
        """execute_test_cases raises TestExecutionError when the set has no tests."""
        mock_test_set = MagicMock()
        mock_test_set.tests = []

        with (
            patch(
                "rhesis.backend.jobs.execution.orchestration.get_test_set",
                return_value=mock_test_set,
            ),
            patch(
                "rhesis.backend.jobs.execution.orchestration.filter_tests_by_tags",
                return_value=[],
            ),
        ):
            from rhesis.backend.jobs.execution.orchestration import (
                execute_test_cases,
            )
            from rhesis.backend.jobs.execution.run import TestExecutionError

            with pytest.raises(TestExecutionError, match="Cannot execute test set with 0 tests"):
                execute_test_cases(session=MagicMock(), test_run=MagicMock(run_config={}))


# ============================================================================
# execute_test_run reads a re-score from the run's run_config
# ============================================================================


class TestRescoreOfARun:
    def test_a_source_run(self):
        from rhesis.backend.app.services.rescore import rescore_of

        source = str(uuid4())
        run = MagicMock(run_config={"rescore": {"source_run_id": source}})

        assert str(rescore_of(run).source_run_id) == source

    def test_a_window(self):
        from rhesis.backend.app.services.rescore import rescore_of

        run = MagicMock(run_config={"rescore": {"window": {"environment": "production"}}})

        assert rescore_of(run).window.environment == "production"

    @pytest.mark.parametrize("run_config", [None, {"execution_mode": "Parallel"}])
    def test_a_run_that_calls_its_endpoint(self, run_config):
        from rhesis.backend.app.services.rescore import rescore_of

        assert rescore_of(MagicMock(run_config=run_config)) is None

    def test_never_both(self):
        from pydantic import ValidationError

        from rhesis.backend.app.services.rescore import Rescore

        with pytest.raises(ValidationError, match="not both"):
            Rescore(source_run_id=uuid4(), window={})
