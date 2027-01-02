"""Trace linking service for connecting traces to test results.

This service handles the linking of traces to test results, which can happen
at two different points in time:
1. After test result creation (catches traces that arrived early)
2. After trace ingestion (catches traces that arrive late)

The service uses a shared implementation to avoid code duplication.
"""

import logging
from typing import List, NamedTuple, Optional, Set

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestExecutionContext
from rhesis.backend.app.crud.telemetry import update_traces_with_test_result_id

logger = logging.getLogger(__name__)


class _TestContext(NamedTuple):
    """The test execution a span belongs to: what its test result is found by."""

    test_run_id: str
    test_id: str
    test_configuration_id: str
    trial_index: int


class TraceLinkingService:
    """Service for linking traces to test results.

    This service provides two entry points for linking traces:
    - link_traces_for_test_result: Called after test result creation
    - link_traces_for_incoming_batch: Called after trace ingestion

    Both use the same underlying implementation to ensure consistency.
    """

    def __init__(self, db: Session):
        """Initialize the linking service.

        Args:
            db: Database session
        """
        self.db = db

    def link_traces_for_test_result(
        self,
        test_run_id: str,
        test_id: str,
        test_configuration_id: str,
        test_result_id: str,
        organization_id: str,
        trial_index: int = 0,
    ) -> int:
        """Link traces after test result creation.

        This is called immediately after a test result is created to link
        any traces that have already arrived (early batches from BatchSpanProcessor).

        Args:
            test_run_id: Test run UUID string
            test_id: Test UUID string
            test_configuration_id: Test configuration UUID string
            test_result_id: Test result UUID string
            organization_id: Organization UUID string

        Returns:
            Number of traces linked
        """
        logger.debug(
            f"[LINKING] Linking traces for test result: "
            f"test_result_id={test_result_id}, test_run_id={test_run_id}"
        )

        return self._find_and_link(
            test_run_id=test_run_id,
            test_id=test_id,
            test_configuration_id=test_configuration_id,
            test_result_id=test_result_id,
            organization_id=organization_id,
            trial_index=trial_index,
        )

    def link_traces_for_incoming_batch(
        self,
        spans: List[models.Trace],
        organization_id: str,
    ) -> int:
        """Link traces after span ingestion.

        This is called after traces are stored in the database to link them
        to test results that may have been created while the traces were in flight
        (late batches from BatchSpanProcessor).

        Args:
            spans: List of stored trace spans
            organization_id: Organization UUID string

        Returns:
            Number of spans linked (0 if no test context or test result not found)
        """
        # One batch can hold the spans of several tests. Sorted, so workers linking the same
        # tests at once lock their spans in the same order.
        return sum(
            self._link_late_spans(test, organization_id) for test in sorted(_tests_of(spans))
        )

    def _link_late_spans(self, test: _TestContext, organization_id: str) -> int:
        """Link one test's spans to its result, if it has one already."""
        test_result = self._find_test_result(**test._asdict(), organization_id=organization_id)
        if not test_result:
            logger.debug(f"[LINKING] Test result not found yet for incoming batch: {test}")
            return 0
        return self._find_and_link(
            **test._asdict(),
            test_result_id=str(test_result.id),
            organization_id=organization_id,
        )

    def _find_test_result(
        self,
        test_run_id: str,
        test_id: str,
        test_configuration_id: str,
        organization_id: str,
        trial_index: int = 0,
    ) -> Optional[models.TestResult]:
        """Find test result by test execution context.

        Args:
            test_run_id: Test run UUID string
            test_id: Test UUID string
            test_configuration_id: Test configuration UUID string
            organization_id: Organization UUID string

        Returns:
            TestResult model or None if not found
        """
        from uuid import UUID

        try:
            test_run_uuid = UUID(test_run_id)
            test_id_uuid = UUID(test_id)
            test_config_uuid = UUID(test_configuration_id)
            org_uuid = UUID(organization_id)
        except (ValueError, AttributeError) as e:
            logger.error(f"[LINKING] Invalid UUID in test context: {e}")
            return None

        result = (
            self.db.query(models.TestResult)
            .filter(
                models.TestResult.test_run_id == test_run_uuid,
                models.TestResult.test_id == test_id_uuid,
                models.TestResult.test_configuration_id == test_config_uuid,
                models.TestResult.organization_id == org_uuid,
                models.TestResult.trial_index == trial_index,
            )
            .first()
        )

        return result

    def _find_and_link(
        self,
        test_run_id: str,
        test_id: str,
        test_configuration_id: str,
        test_result_id: str,
        organization_id: str,
        trial_index: int = 0,
    ) -> int:
        """Shared implementation for linking traces to test result.

        This method is called by both entry points to perform the actual linking.
        It delegates to the CRUD layer for the database operation.

        Args:
            test_run_id: Test run UUID string
            test_id: Test UUID string
            test_configuration_id: Test configuration UUID string
            test_result_id: Test result UUID string
            organization_id: Organization UUID string

        Returns:
            Number of traces linked
        """
        linked = update_traces_with_test_result_id(
            db=self.db,
            test_run_id=test_run_id,
            test_id=test_id,
            test_configuration_id=test_configuration_id,
            test_result_id=test_result_id,
            organization_id=organization_id,
            trial_index=trial_index,
        )
        if linked:
            self._link_stored_results(test_result_id)
        return linked

    def _link_stored_results(self, test_result_id: str) -> None:
        """Spans that arrive after their test result's rows were written give those rows
        their trace now. A failure here leaves the link itself standing; the hourly
        reconcile job fills them in later."""
        from rhesis.backend.app.services.metric_results import link_test_result_rows

        try:
            with self.db.begin_nested():
                link_test_result_rows(self.db, test_result_id)
        except Exception:
            logger.warning(
                f"[LINKING] Could not give test result {test_result_id}'s stored metric "
                "results their trace; the reconcile job will",
                exc_info=True,
            )


def _tests_of(spans: List[models.Trace]) -> Set[_TestContext]:
    """The test executions the spans belong to. Spans outside a test are left out."""
    tests, incomplete = set(), set()
    for span in spans:
        if not span.test_run_id or not span.test_id:
            continue
        configuration_id = (span.attributes or {}).get(
            TestExecutionContext.SpanAttributes.TEST_CONFIGURATION_ID
        )
        run_id, test_id = str(span.test_run_id), str(span.test_id)
        if configuration_id:
            tests.add(_TestContext(run_id, test_id, str(configuration_id), _trial_of(span)))
        else:
            incomplete.add((run_id, test_id))
    for run_id, test_id in incomplete:
        logger.warning(
            f"[LINKING] Test trace missing test_configuration_id in attributes: "
            f"test_run_id={run_id}, test_id={test_id}"
        )
    return tests


def _trial_of(span: models.Trace) -> int:
    """The trial a span belongs to; spans of trial 0 may not say."""
    names, attributes = TestExecutionContext.SpanAttributes, span.attributes or {}
    value = attributes.get(names.TRIAL_INDEX, attributes.get(names.TRIAL_INDEX_0_24, 0))
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
