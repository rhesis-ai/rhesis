"""
Main orchestration module for test execution.

This module determines the execution mode and delegates to the appropriate
execution strategy (parallel, batch, or sequential).
"""

import logging
from typing import Any, Dict

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.schemas.explorer_metadata import TOPIC_MARKER_LABEL
from rhesis.backend.app.services.run_config import only_test_ids
from rhesis.backend.app.services.test_set import (
    filter_tests_by_tags,
    get_test_set,
    no_tagged_tests_message,
    tagged_test_filter,
    tagged_test_match,
)
from rhesis.backend.jobs.enums import ExecutionMode
from rhesis.backend.jobs.execution.batch import execute_tests_as_batch
from rhesis.backend.jobs.execution.modes import get_execution_mode
from rhesis.backend.jobs.execution.run import TestExecutionError
from rhesis.backend.jobs.execution.sequential import execute_tests_sequentially

logger = logging.getLogger(__name__)


def _is_topic_marker(test: Test) -> bool:
    metadata = test.test_metadata
    return isinstance(metadata, dict) and metadata.get("label") == TOPIC_MARKER_LABEL


def execute_test_cases(
    session: Session,
    test_run: TestRun,
    reference_test_run_id: str | None = None,
    trace_id: str | None = None,
    on_progress=None,
    on_emit=None,
    on_test_phase=None,
) -> Dict[str, Any]:
    """Execute test cases based on the configured execution mode.

    Args:
        session: Database session
        test_run: Test run model
        reference_test_run_id: Optional previous test run ID for re-scoring
        trace_id: Optional trace ID for trace-based evaluation
        on_progress: Optional callback(current, total) to update job progress
        on_emit: Optional callback(message) to write activity log entries
        on_test_phase: Optional callback(test_id, phase) for "generating" /
            "evaluating" transitions, batch mode only (see sequential.py for
            why the sequential path only ever reports "generating")
    """

    test_set = get_test_set(session, str(test_run.test_set_id), str(test_run.organization_id))
    tests_tagged = tagged_test_filter(test_run.run_config)
    match = tagged_test_match(test_run.run_config)
    tests = filter_tests_by_tags(session, test_set.id, test_set.tests, tests_tagged, match=match)
    # The explorer's topic markers hold its tree, not something to send.
    tests = [t for t in tests if not _is_topic_marker(t)]
    only = only_test_ids(test_run)
    if only is not None:
        tests = [t for t in tests if t.id in only]
    if not tests:
        if tests_tagged:
            raise TestExecutionError(no_tagged_tests_message(test_set.name, tests_tagged))
        raise TestExecutionError(
            "Cannot execute test set with 0 tests. Please add tests before executing."
        )

    execution_mode = get_execution_mode(test_run)
    logger.info(f"Executing test run {test_run.id} in {execution_mode.value} mode")

    mode_label = "sequential" if execution_mode == ExecutionMode.SEQUENTIAL else "batch"
    if on_emit:
        on_emit(f"Execution mode: {mode_label}, {len(tests)} tests")

    if execution_mode == ExecutionMode.SEQUENTIAL:
        return execute_tests_sequentially(
            session,
            test_run,
            tests,
            reference_test_run_id=reference_test_run_id,
            trace_id=trace_id,
            on_progress=on_progress,
            on_emit=on_emit,
            on_test_phase=on_test_phase,
        )
    else:
        return execute_tests_as_batch(
            session,
            test_run,
            tests,
            reference_test_run_id=reference_test_run_id,
            trace_id=trace_id,
            on_progress=on_progress,
            on_emit=on_emit,
            on_test_phase=on_test_phase,
        )
