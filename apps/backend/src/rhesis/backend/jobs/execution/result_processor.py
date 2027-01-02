"""
Test result processing utilities.

This module contains helper functions for processing and analyzing test execution results,
calculating statistics, determining status, and formatting data for reporting.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from rhesis.backend.app import schemas
from rhesis.backend.app.crud.test_run import update_test_run
from rhesis.backend.app.crud.test_trials import TestInRun, get_trials
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.outcomes import Outcome, outcome_of_trials
from rhesis.backend.jobs.enums import RunStatus
from rhesis.backend.jobs.execution.run import announce_when_committed
from rhesis.backend.jobs.utils import format_execution_time, format_execution_time_from_ms

_STATISTIC_OF = {
    Outcome.PASS: "passed",
    Outcome.FAIL: "failed",
    Outcome.ERROR: "errors",
    Outcome.CANCELLED: "cancelled",
}


def get_test_statistics(test_run: TestRun, db) -> Tuple[int, int, int, int, int]:
    """The counts of :func:`get_result_statistics`, with a test that was played several
    times counted once (see ``crud/test_trials.py``)."""
    org_id = str(test_run.organization_id) if test_run.organization_id else None
    trials = get_trials(db, [test_run.id], org_id)
    if not trials:
        return get_result_statistics(test_run, db)
    counts = get_test_statistics_for_runs(db, [test_run.id], org_id, trials)[str(test_run.id)]
    return (
        counts["total"],
        counts["passed"],
        counts["failed"],
        counts["errors"] + counts["cancelled"],
        counts["cancelled"],
    )


def get_result_statistics(test_run: TestRun, db) -> Tuple[int, int, int, int, int]:
    """
    Calculate statistics over a run's results, every trial on its own, in SQL.

    Grouped by ``execution``/``verdict`` (see ``app/outcomes.py``) -- the
    source of truth every write path sets atomically -- rather than the
    legacy ``status`` name and its synonym lists.
    Uses database-level aggregation for optimal performance.

    Args:
        test_run: The test run to analyze
        db: Database session for queries

    Returns:
        Tuple of (total_tests, tests_passed, tests_failed, execution_errors,
        tests_cancelled). ``execution_errors`` includes the cancelled tests, which
        the run status counts as unexecuted; ``tests_cancelled`` names them on
        their own, since the pass rate leaves them out.
    """
    from sqlalchemy import func

    from rhesis.backend.app import models

    # Build base filter conditions
    base_filters = [models.TestResult.test_run_id == test_run.id]
    if test_run.organization_id:
        base_filters.append(models.TestResult.organization_id == test_run.organization_id)

    # Use SQL aggregation to count tests by (execution, verdict)
    # This is much more efficient than loading all results into memory
    counts = (
        db.query(
            models.TestResult.execution,
            models.TestResult.verdict,
            func.count().label("count"),
        )
        .filter(*base_filters)
        .group_by(models.TestResult.execution, models.TestResult.verdict)
        .all()
    )

    tests_passed = 0
    tests_failed = 0
    execution_errors = 0
    tests_cancelled = 0

    for execution, verdict, count in counts:
        if execution == "ok" and verdict == "pass":
            tests_passed += count
        elif execution == "ok" and verdict == "fail":
            tests_failed += count
        elif execution in ("error", "cancelled"):
            execution_errors += count
            if execution == "cancelled":
                tests_cancelled += count
        # ok/inconclusive and not_run/running carry neither a pass, a fail,
        # nor an error -- they fall out of all three buckets, same as an
        # unrecognized status name used to.

    # Get total count efficiently
    # A TestResult column, not count(*): a bare count() names no entity, so the tenant and
    # soft-delete criteria would not be attached. test_run_id is also the index key.
    total_tests = (
        db.query(func.count(models.TestResult.test_run_id)).filter(*base_filters).scalar()
    ) or 0

    return total_tests, tests_passed, tests_failed, execution_errors, tests_cancelled


def count_not_applicable_tests(test_run: TestRun, db) -> int:
    """The run's tests whose every metric was not applicable, in every trial."""
    from rhesis.backend.app import models
    from rhesis.backend.app.outcomes import Execution, Verdict, nothing_applied

    result = models.TestResult
    rows = db.query(result.id, result.test_id, result.test_metrics).filter(
        result.test_run_id == test_run.id,
        result.execution == Execution.OK.value,
        result.verdict == Verdict.INCONCLUSIVE.value,
    )
    org_id = str(test_run.organization_id) if test_run.organization_id else None
    trials = {
        test_id: outcome_of_trials(outcomes)
        for (_, test_id), outcomes in get_trials(db, [test_run.id], org_id).items()
    }
    none_applied: Dict[Any, bool] = {}
    for result_id, test_id, metrics in rows.yield_per(500):
        if trials.get(test_id, Outcome.INCONCLUSIVE) != Outcome.INCONCLUSIVE:
            continue
        key = test_id if test_id in trials else result_id
        applied = not nothing_applied((metrics or {}).get("metrics"))
        none_applied[key] = none_applied.get(key, True) and not applied
    return sum(none_applied.values())


def get_test_statistics_for_runs(
    db,
    test_run_ids,
    organization_id: Optional[str] = None,
    trials: Optional[Dict[TestInRun, List[Outcome]]] = None,
) -> Dict[str, Dict[str, int]]:
    """Aggregate per-run pass/fail/error counts.

    A test that was played several times counts once (see ``crud/test_trials.py``); pass
    ``trials`` when they are already read.

    Batched counterpart of :func:`get_test_statistics`. Used by list-style
    endpoints (e.g. ``GET /experiments/{id}/results``) that need accurate
    counts for many runs at once without paying the N+1 cost of one
    query per run.

    Counts are derived from ``test_result.execution``/``verdict`` (see
    ``app/outcomes.py``), the same source of truth the single-run helper
    uses. This mirrors what the test run detail page renders via
    ``getEffectiveTestResultStatus``'s priority-2 path (backend status,
    which already reflects metric and turn overrides); it does not apply
    per-result human review overrides, which are a UI-side refinement.

    Args:
        db: Database session.
        test_run_ids: Iterable of test_run IDs to aggregate. Strings or
            UUIDs are both accepted; the result dict is keyed by the
            stringified IDs for stable JSON consumption.
        organization_id: Optional tenant filter; included when set to
            mirror the single-run helper's behaviour.

    Returns:
        Dict mapping each ``str(test_run_id)`` to a dict with keys
        ``total``, ``passed``, ``failed``, ``errors``, ``cancelled``. Runs absent from
        the query (no test_results yet) get a zero-filled entry so the
        caller can index unconditionally. ``total`` counts every result
        row for the run, including ones that land in none of
        passed/failed/errors (an inconclusive verdict, or a result still
        in flight) -- the three buckets need not sum to it.
    """
    from sqlalchemy import func, or_, tuple_

    from rhesis.backend.app import models

    run_id_strs = [str(rid) for rid in test_run_ids]
    stats: Dict[str, Dict[str, int]] = {
        rid: {"total": 0, "passed": 0, "failed": 0, "errors": 0, "cancelled": 0}
        for rid in run_id_strs
    }
    if not run_id_strs:
        return stats

    filters = [models.TestResult.test_run_id.in_(run_id_strs)]
    if organization_id:
        filters.append(models.TestResult.organization_id == organization_id)

    if trials is None:
        trials = get_trials(db, run_id_strs, organization_id)
    for (run_id, _), outcomes in trials.items():
        bucket = stats[str(run_id)]
        bucket["total"] += 1
        key = _STATISTIC_OF.get(outcome_of_trials(outcomes))
        if key:
            bucket[key] += 1
    if trials:
        filters.append(
            or_(
                models.TestResult.test_id.is_(None),
                tuple_(models.TestResult.test_run_id, models.TestResult.test_id).notin_(
                    list(trials)
                ),
            )
        )

    rows = (
        db.query(
            models.TestResult.test_run_id.label("run_id"),
            models.TestResult.execution,
            models.TestResult.verdict,
            func.count().label("count"),
        )
        .filter(*filters)
        .group_by(
            models.TestResult.test_run_id, models.TestResult.execution, models.TestResult.verdict
        )
        .all()
    )

    for run_id, execution, verdict, count in rows:
        bucket = stats.setdefault(
            str(run_id),
            {"total": 0, "passed": 0, "failed": 0, "errors": 0, "cancelled": 0},
        )
        bucket["total"] += count
        if execution == "ok" and verdict == "pass":
            bucket["passed"] += count
        elif execution == "ok" and verdict == "fail":
            bucket["failed"] += count
        elif execution == "error":
            bucket["errors"] += count
        elif execution == "cancelled":
            # Kept apart from errors: a cancelled test never got a result, so
            # the pass rate leaves it out.
            bucket["cancelled"] += count

    return stats


def inject_annotation_counts_into_serialized_runs(
    serialized_runs: list[dict],
    annotation_stats: Dict[str, Dict[str, int]],
) -> None:
    """Merge per-run annotation aggregates into each run's ``counts`` dict."""
    empty = {"annotated_tests": 0, "corrected_tests": 0}
    for item in serialized_runs:
        bucket = annotation_stats.get(str(item.get("id")), empty)
        counts = item.get("counts") or {}
        counts.update(bucket)
        item["counts"] = counts


def determine_overall_status(
    tests_passed: int, tests_failed: int, execution_errors: int, total_tests: int, logger_func
) -> Tuple[str, str, str]:
    """
    Determine the overall status of the test run.

    Args:
        tests_passed: Number of passed tests
        tests_failed: Number of failed tests
        execution_errors: Number of tests with execution errors (couldn't execute)
        total_tests: Total number of tests
        logger_func: Logging function for debug messages

    Returns:
        Tuple of (overall_status, email_status, execution_status)

    Status Logic:
        - FAILED: No tests in the run OR all tests had execution errors
        - COMPLETED: All tests executed successfully (regardless of pass/fail)
        - PARTIAL: Some tests executed, some had execution errors (incomplete)

    Execution Status (for subject line):
        - "Complete": All tests executed (execution_errors == 0)
        - "Partial": Some tests executed, some had errors
        - "Failed": No tests or all tests failed to execute
    """
    logger_func(
        "debug",
        f"Status calculation: tests_passed={tests_passed}, tests_failed={tests_failed}, "
        f"execution_errors={execution_errors}, total_tests={total_tests}",
    )

    # No tests at all - mark as failed
    if total_tests == 0:
        overall_status, email_status, execution_status = RunStatus.FAILED.value, "failed", "Failed"
        logger_func("debug", "Status logic: No tests in run -> FAILED")

    # All tests executed successfully (even if some assertions failed)
    elif execution_errors == 0:
        overall_status = RunStatus.COMPLETED.value
        # Email status reflects test results
        email_status = "success" if tests_failed == 0 else "failed"
        execution_status = "Complete"
        logger_func(
            "debug", f"Status logic: All tests executed -> COMPLETED (email: {email_status})"
        )

    # All tests had execution errors (none could execute)
    elif execution_errors == total_tests:
        overall_status, email_status, execution_status = RunStatus.FAILED.value, "failed", "Failed"
        logger_func("debug", "Status logic: All tests had execution errors -> FAILED")

    # Mixed: some executed, some didn't (incomplete execution)
    else:
        overall_status, email_status, execution_status = (
            RunStatus.PARTIAL.value,
            "partial",
            "Partial",
        )
        logger_func("debug", "Status logic: Some tests executed, some had errors -> PARTIAL")

    return overall_status, email_status, execution_status


def get_test_context(test_configuration) -> Tuple[str, str, str, str]:
    """
    Extract test context information from test configuration.

    Args:
        test_configuration: The test configuration object

    Returns:
        Tuple of (test_set_name, endpoint_name, endpoint_id, project_name)
    """
    defaults = ("Unknown Test Set", "Unknown Endpoint", "N/A", "Unknown Project")

    if not test_configuration:
        return defaults

    test_set_name = defaults[0]
    endpoint_name = defaults[1]
    endpoint_id = defaults[2]
    project_name = defaults[3]

    # Get test set information
    if hasattr(test_configuration, "test_set") and test_configuration.test_set:
        test_set_name = test_configuration.test_set.name

    # Get endpoint information
    if hasattr(test_configuration, "endpoint") and test_configuration.endpoint:
        endpoint_name = test_configuration.endpoint.name
        endpoint_id = str(test_configuration.endpoint.id)

        # Get project information
        if hasattr(test_configuration.endpoint, "project") and test_configuration.endpoint.project:
            project_name = test_configuration.endpoint.project.name

    return test_set_name, endpoint_name, endpoint_id, project_name


def calculate_execution_time(
    test_run: TestRun, completion_time: datetime, logger_func
) -> Optional[str]:
    """
    Calculate execution time for the test run.

    Args:
        test_run: The test run to calculate time for
        completion_time: The completion time to use
        logger_func: Logging function for debug messages

    Returns:
        Formatted execution time string or None
    """
    if not (test_run.attributes and isinstance(test_run.attributes, dict)):
        logger_func(
            "debug", f"No test run attributes available or not a dict: {test_run.attributes}"
        )
        return None

    # First try to get pre-calculated execution time
    total_time_ms = test_run.attributes.get("total_execution_time_ms")
    logger_func("debug", f"Found total_execution_time_ms in attributes: {total_time_ms}")

    if total_time_ms:
        execution_time = format_execution_time_from_ms(total_time_ms)
        logger_func(
            "debug", f"Formatted execution time from total_execution_time_ms: {execution_time}"
        )
        return execution_time

    # Calculate from started_at and current completion time
    started_at = test_run.attributes.get("started_at")
    logger_func(
        "debug",
        f"Found started_at: {started_at}, using completion_time: {completion_time.isoformat()}",
    )

    if not started_at:
        logger_func("debug", "No started_at timestamp found in test run attributes")
        return None

    try:
        # Parse start timestamp and use current completion time
        start_time = datetime.fromisoformat(started_at.replace("Z", "+00:00"))

        # Calculate duration in seconds
        duration_seconds = (completion_time - start_time).total_seconds()
        execution_time = format_execution_time(duration_seconds)
        logger_func(
            "debug",
            f"Calculated execution time from started_at to now: "
            f"{execution_time} ({duration_seconds} seconds)",
        )
        return execution_time
    except Exception as e:
        logger_func("warning", "Failed to calculate execution time from timestamps", error=str(e))
        return None


def update_test_run_status(
    db,
    test_run: TestRun,
    overall_status: str,
    completion_time: datetime,
    execution_time: Optional[str],
    logger_func,
) -> None:
    """
    Update the test run with final status and completion information.

    Args:
        db: Database session
        test_run: The test run to update
        overall_status: The final status to set
        completion_time: The completion time
        execution_time: The calculated execution time
        logger_func: Logging function for debug messages
    """
    from rhesis.backend.app.models.status import Status
    from rhesis.backend.app.utils.crud_utils import get_or_create_status

    # Log current status before update. An explicit, single-column query rather
    # than test_run.status: test_run is handed in already-fetched by callers
    # that don't all eager-load it, and this is only for a log line.
    current_status_name = (
        db.query(Status.name).filter(Status.id == test_run.status_id).scalar()
        if test_run.status_id
        else None
    ) or "None"
    logger_func(
        "info", f"Current test run status: {current_status_name}, updating to: {overall_status}"
    )

    new_status = get_or_create_status(
        db, overall_status, "TestRun", organization_id=str(test_run.organization_id)
    )
    logger_func("debug", f"Got status object: {new_status.name} (id: {new_status.id})")

    # Update attributes to mark completion
    completion_time_iso = completion_time.isoformat()
    updated_attributes = test_run.attributes.copy() if test_run.attributes else {}
    # Left by a failed attempt that a retry has now got past.
    updated_attributes.pop("error", None)
    updated_attributes.update(
        {
            "completed_at": completion_time_iso,
            "final_status": overall_status,
            "task_state": overall_status,
            "status": overall_status,
            "collect_results_completed": True,
            "updated_at": completion_time_iso,
        }
    )

    # A version the endpoint reported itself beats the endpoint's configured value. Done
    # here rather than per worker because collect_results runs once per run, so there is no
    # read-modify-write race on attributes. Best-effort: a run must still reach a terminal
    # status if this lookup fails.
    try:
        from rhesis.backend.app.services.version_info import apply_reported_version_info

        apply_reported_version_info(db, test_run=test_run, attributes=updated_attributes)
    except Exception as e:
        logger_func("warning", "Failed to resolve reported version_info", error=str(e))

    # Add total_execution_time_ms for future clients if we calculated it
    if execution_time and updated_attributes.get("started_at"):
        try:
            # Calculate duration in milliseconds from timestamps for storage
            start_time = datetime.fromisoformat(
                updated_attributes["started_at"].replace("Z", "+00:00")
            )
            duration_ms = int((completion_time - start_time).total_seconds() * 1000)
            updated_attributes["total_execution_time_ms"] = duration_ms
            logger_func("debug", f"Added total_execution_time_ms to attributes: {duration_ms}ms")
        except Exception as e:
            logger_func(
                "warning", "Failed to calculate total_execution_time_ms for storage", error=str(e)
            )

    # Update the test run
    update_data = {"status_id": new_status.id, "attributes": updated_attributes}

    logger_func("debug", f"Updating test run with status_id: {new_status.id}")
    updated_test_run = update_test_run(
        db,
        test_run.id,
        schemas.TestRunUpdate(**update_data),
        organization_id=str(test_run.organization_id),
        user_id=str(test_run.user_id),
    )
    announce_when_committed(db, test_run, overall_status)

    # Verify the update worked
    if updated_test_run and updated_test_run.status:
        logger_func(
            "info", f"Test run status successfully updated to: {updated_test_run.status.name}"
        )
    else:
        logger_func("warning", "Test run status update may have failed - no status returned")

    # Transaction commit is handled by the session context manager


def format_status_details(
    tests_passed: int,
    tests_failed: int,
    execution_errors: int,
    tests_not_applicable: int = 0,
    tests_inconclusive: int = 0,
) -> str:
    """
    Format status details for email display.

    Args:
        tests_passed: Number of passed tests
        tests_failed: Number of failed tests
        execution_errors: Number of tests with execution errors
        tests_not_applicable: Number of tests no metric applied to
        tests_inconclusive: Number of other tests that reached no verdict

    Returns:
        Formatted status details string
    """
    status_details = []
    if tests_passed > 0:
        status_details.append(f"{tests_passed} test{'s' if tests_passed != 1 else ''} passed")
    if tests_failed > 0:
        status_details.append(f"{tests_failed} test{'s' if tests_failed != 1 else ''} failed")
    if execution_errors > 0:
        status_details.append(
            f"{execution_errors} test{'s' if execution_errors != 1 else ''} had execution errors"
        )

    for count, label in (
        (tests_not_applicable, "not applicable"),
        (tests_inconclusive, "inconclusive"),
    ):
        if count > 0:
            status_details.append(f"{count} test{'s' if count != 1 else ''} {label}")

    return ", ".join(status_details) if status_details else "No tests executed"


def build_summary_data(
    test_run_id: str,
    email_status: str,
    execution_status: str,
    total_tests: int,
    tests_passed: int,
    tests_failed: int,
    execution_errors: int,
    execution_time: Optional[str],
    test_set_name: str,
    endpoint_name: str,
    endpoint_id: str,
    project_name: str,
    completion_time: datetime,
    tests_cancelled: int = 0,
    tests_not_applicable: int = 0,
) -> Dict[str, Any]:
    """
    Build the summary data dictionary to return from the task.

    Args:
        test_run_id: ID of the test run
        email_status: Status for email notifications (kept for backward compatibility)
        execution_status: Execution status for subject line ("Complete", "Partial", or "Failed")
        total_tests: Total number of tests
        tests_passed: Number of passed tests
        tests_failed: Number of failed tests
        execution_errors: Number of tests with execution errors
        execution_time: Formatted execution time
        test_set_name: Name of the test set
        endpoint_name: Name of the endpoint
        endpoint_id: ID of the endpoint, for the frontend link
        project_name: Name of the project
        completion_time: Completion timestamp
        tests_cancelled: How many of execution_errors were cancelled rather than errored
        tests_not_applicable: How many tests no metric applied to

    Returns:
        Dictionary containing test execution summary
    """
    counted = tests_passed + tests_failed + execution_errors + tests_not_applicable
    tests_inconclusive = max(total_tests - counted, 0)
    return {
        "test_run_id": test_run_id,
        "status": email_status,
        "execution_status": execution_status,
        "total_tests": total_tests,
        "tests_passed": tests_passed,
        "tests_failed": tests_failed,
        "execution_errors": execution_errors,
        "tests_cancelled": tests_cancelled,
        "tests_not_applicable": tests_not_applicable,
        "tests_inconclusive": tests_inconclusive,
        # The errors the pass rate counts as failed: execution_errors without the
        # cancelled tests, worked out here where both counts come from one query.
        "tests_errored": execution_errors - tests_cancelled,
        "execution_time": execution_time,
        "status_details": format_status_details(
            tests_passed,
            tests_failed,
            execution_errors,
            tests_not_applicable,
            tests_inconclusive,
        ),
        "test_set_name": test_set_name,
        "endpoint_name": endpoint_name,
        "endpoint_id": endpoint_id,
        "project_name": project_name,
        "completed_at": completion_time.strftime("%Y-%m-%d %H:%M:%S"),
    }


class TestRunProcessor:
    """
    A processor class for handling test run result collection and analysis.

    This class encapsulates all the logic for processing test execution results,
    making it easier to test and reuse across different contexts.
    """

    def __init__(self, logger_func):
        """
        Initialize the processor with a logging function.

        Args:
            logger_func: Function to use for logging (e.g., self.log_with_context)
        """
        self.logger_func = logger_func

    def process_test_run_results(
        self, db, test_run: TestRun, test_run_id: str, completion_time: datetime
    ) -> Dict[str, Any]:
        """
        Process all aspects of test run result collection.

        Args:
            db: Database session
            test_run: The test run to process
            test_run_id: ID of the test run
            completion_time: When the processing completed

        Returns:
            Dictionary containing test execution summary
        """
        # Never overwrite a terminal Cancelled status.  This guards against
        # a race where collect_results is dispatched just before or during
        # cancellation and would otherwise set the status to Failed/Completed.
        current_status = test_run.status.name if test_run.status else None
        if current_status == RunStatus.CANCELLED.value:
            self.logger_func(
                "info",
                f"Test run {test_run_id} is already Cancelled — skipping status update",
            )
            return build_summary_data(
                test_run_id,
                "cancelled",
                "Cancelled",
                0,
                0,
                0,
                0,
                None,
                "",
                "",
                "",
                "",
                completion_time,
            )

        # Whether everything could run is about every trial; the counts are about tests.
        total_results, _, _, result_errors, _ = get_result_statistics(test_run, db)
        total_tests, tests_passed, tests_failed, execution_errors, tests_cancelled = (
            get_test_statistics(test_run, db)
        )
        self.logger_func(
            "debug",
            f"Test statistics: total={total_tests}, passed={tests_passed}, "
            f"failed={tests_failed}, execution_errors={execution_errors}",
        )

        # Determine overall status
        overall_status, email_status, execution_status = determine_overall_status(
            tests_passed, tests_failed, result_errors, total_results, self.logger_func
        )
        self.logger_func(
            "info",
            f"Determined status: {overall_status} "
            f"(email: {email_status}, execution: {execution_status})",
        )

        # Get test context information
        test_configuration = test_run.test_configuration
        test_set_name, endpoint_name, endpoint_id, project_name = get_test_context(
            test_configuration
        )

        # Calculate execution time
        execution_time = calculate_execution_time(test_run, completion_time, self.logger_func)

        # Update test run status and attributes
        update_test_run_status(
            db, test_run, overall_status, completion_time, execution_time, self.logger_func
        )

        # Build and return summary data
        summary = build_summary_data(
            test_run_id,
            email_status,
            execution_status,
            total_tests,
            tests_passed,
            tests_failed,
            execution_errors,
            execution_time,
            test_set_name,
            endpoint_name,
            endpoint_id,
            project_name,
            completion_time,
            tests_cancelled=tests_cancelled,
            tests_not_applicable=count_not_applicable_tests(test_run, db),
        )
        summary["total_results"] = total_results
        return summary
