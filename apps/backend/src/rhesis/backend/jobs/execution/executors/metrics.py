"""Metrics processing and evaluation utilities."""

import logging
from typing import Any, Dict

from rhesis.backend.app.outcomes import (
    classify_metrics,
    outcome_of,
    outcome_to_test_result_status_name,
)

logger = logging.getLogger(__name__)


def determine_status_from_metrics(metrics: Dict[str, Any]) -> str:
    """
    Determine test status from metric results.

    Thin wrapper over the single classifier in app/outcomes.py -- see
    playground/outcome-model/inventory.md section 4.1 for the seven
    duplicated copies of this rule this one replaces. No HTTP-error
    awareness: this call site's caller never persists a TestResult row (a
    no-DB preview response), so there is no status_id to correct after the
    fact if the caller later learns the invocation itself failed.

    Returns:
        "Pass" if all metrics passed, "Fail" if any definitively failed,
        "Inconclusive" if the only disagreement is a metric with no
        pass/fail verdict to give, "Error" if nothing could be evaluated
        (no metrics, or a metric crashed while evaluating).
    """
    execution, verdict = classify_metrics(metrics)
    return outcome_to_test_result_status_name(outcome_of(execution, verdict))
