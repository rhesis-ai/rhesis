"""Picking a run's tests and handing them to the engine."""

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
from rhesis.backend.jobs.execution.engine import run_plays
from rhesis.backend.jobs.execution.engine.limits import execution_mode
from rhesis.backend.jobs.execution.run import TestExecutionError

logger = logging.getLogger(__name__)


def _is_topic_marker(test: Test) -> bool:
    metadata = test.test_metadata
    return isinstance(metadata, dict) and metadata.get("label") == TOPIC_MARKER_LABEL


def execute_test_cases(
    session: Session,
    test_run: TestRun,
    on_progress=None,
    on_emit=None,
    on_test_phase=None,
) -> Dict[str, Any]:
    """Run the run's tests on the engine.

    ``on_progress(current, total)`` updates the job's progress, ``on_emit(message)`` writes
    the activity log and ``on_test_phase(test_id, phase)`` drives the live grid.
    """

    test_set = get_test_set(session, str(test_run.test_set_id), str(test_run.organization_id))
    tests_tagged = tagged_test_filter(test_run.run_config)
    match = tagged_test_match(test_run.run_config)
    # Run them in the grid's order: the metric plan's `test_order` is `ORDER BY Test.id`,
    # so the live strip sweeps across instead of filling scattered positions.
    tests = sorted(
        filter_tests_by_tags(session, test_set.id, test_set.tests, tests_tagged, match=match),
        key=lambda test: str(test.id),
    )
    # The explorer's topic markers hold its tree, and an empty test has nothing to send.
    tests = [t for t in tests if not (_is_topic_marker(t) or t.has_nothing_to_send)]
    only = only_test_ids(test_run)
    if only is not None:
        tests = [t for t in tests if t.id in only]
    if not tests:
        if tests_tagged:
            raise TestExecutionError(no_tagged_tests_message(test_set.name, tests_tagged))
        raise TestExecutionError(
            "Cannot execute test set with 0 tests. Please add tests before executing."
        )

    mode = execution_mode(test_run)
    logger.info(f"Executing test run {test_run.id} in {mode.value} mode")
    if on_emit:
        on_emit(f"Execution mode: {mode.value.lower()}, {len(tests)} tests")
    return run_plays(
        session,
        test_run,
        tests,
        mode,
        test_set,
        on_progress=on_progress,
        on_emit=on_emit,
        on_test_phase=on_test_phase,
    )
