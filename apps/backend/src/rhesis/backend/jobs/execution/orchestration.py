"""
Main orchestration module for test execution.

This module determines the execution mode and delegates to the appropriate
execution strategy (parallel, batch, or sequential).
"""

import logging
from typing import Any, Dict

from sqlalchemy.orm import Session

from rhesis.backend.app.crud.test_set import get_test_versions
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.schemas.explorer_metadata import TOPIC_MARKER_LABEL
from rhesis.backend.app.services.test_set import (
    count_test_set_tests,
    filter_tests_by_tags,
    get_test_set,
    no_tagged_tests_message,
    run_test_ids,
    tagged_test_filter,
    tagged_test_match,
)
from rhesis.backend.jobs.enums import ExecutionMode
from rhesis.backend.jobs.execution.batch import execute_tests_as_batch
from rhesis.backend.jobs.execution.modes import get_execution_mode
from rhesis.backend.jobs.execution.run import TestExecutionError
from rhesis.backend.jobs.execution.sequential import execute_tests_sequentially

logger = logging.getLogger(__name__)


def _is_topic_marker(test: Any) -> bool:
    metadata = test.test_metadata
    return isinstance(metadata, dict) and metadata.get("label") == TOPIC_MARKER_LABEL


def execute_test_cases(
    session: Session,
    test_config: TestConfiguration,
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
        test_config: Test configuration model
        test_run: Test run model
        reference_test_run_id: Optional previous test run ID for re-scoring
        trace_id: Optional trace ID for trace-based evaluation
        on_progress: Optional callback(current, total) to update job progress
        on_emit: Optional callback(message) to write activity log entries
        on_test_phase: Optional callback(test_id, phase) for "generating" /
            "evaluating" transitions, batch mode only (see sequential.py for
            why the sequential path only ever reports "generating")
    """

    test_set = get_test_set(session, str(test_config.test_set_id), str(test_config.organization_id))
    tests_tagged = tagged_test_filter(test_config.attributes)
    match = tagged_test_match(test_config.attributes)
    test_ids = run_test_ids(test_config.attributes)
    if (
        count_test_set_tests(session, test_set.id, tests_tagged, match=match, test_ids=test_ids)
        == 0
    ):
        if tests_tagged:
            raise TestExecutionError(no_tagged_tests_message(test_set.name, tests_tagged))
        raise TestExecutionError(
            "Cannot execute test set with 0 tests. Please add tests before executing."
        )

    in_run = (
        test_set.tests if test_ids is None else get_test_versions(session, test_set.id, test_ids)
    )
    # The Explorer's topic markers hold its tree and ask nothing.
    in_run = [test for test in in_run if not _is_topic_marker(test)]
    # Run them in the order the grid shows them. `test_set.tests` comes back in
    # whatever order the join produced, while the metric plan's `test_order`
    # snapshot is `ORDER BY Test.id`, so without this the live strip fills in
    # scattered positions instead of sweeping across.
    tests = sorted(
        filter_tests_by_tags(
            session, test_set.id, in_run, tests_tagged, match=match, test_ids=test_ids
        ),
        key=lambda test: str(test.id),
    )

    execution_mode = get_execution_mode(test_config)
    logger.info(f"Executing test configuration {test_config.id} in {execution_mode.value} mode")

    mode_label = "sequential" if execution_mode == ExecutionMode.SEQUENTIAL else "batch"
    if on_emit:
        on_emit(f"Execution mode: {mode_label}, {len(tests)} tests")

    if execution_mode == ExecutionMode.SEQUENTIAL:
        return execute_tests_sequentially(
            session,
            test_config,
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
            test_config,
            test_run,
            tests,
            reference_test_run_id=reference_test_run_id,
            trace_id=trace_id,
            on_progress=on_progress,
            on_emit=on_emit,
            on_test_phase=on_test_phase,
        )
