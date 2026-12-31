"""Data retrieval utilities for test execution."""

import logging
from typing import TYPE_CHECKING, List, Literal, Optional, Tuple, Union, overload
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.services.run_metrics import apply_run_targets, run_targets
from rhesis.backend.app.utils.garak_nul_escape import decode_prompt
from rhesis.backend.app.utils.query_utils import include
from rhesis.backend.jobs.execution.metrics_utils import get_requirement_metrics

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from rhesis.backend.app.models.test_configuration import TestConfiguration
    from rhesis.backend.app.models.test_set import TestSet


def get_test_and_prompt(
    db: Session, test_id: str, organization_id: Optional[str] = None
) -> Tuple[Test, str, str]:
    """
    Retrieve test and its associated prompt data.

    For single-turn tests, validates that a prompt exists.
    For multi-turn tests, validates that test_configuration has a goal defined.

    Returns:
        Tuple of (test, prompt_content, expected_response)
        For multi-turn tests, prompt_content is empty string and expected_response is empty

    Raises:
        ValueError: If test is not found or validation fails
    """
    from rhesis.backend.app.utils.crud_utils import get_item_detail
    from rhesis.backend.app.utils.database_exceptions import ItemDeletedException

    # Raised as ValueError (not ItemDeletedException) so every failure mode of
    # this function shares one exception type -- callers only catch/re-raise
    # generically, so this is purely about message clarity ("deleted" vs
    # "not found"), not Celery retry semantics.
    try:
        test = get_item_detail(
            db,
            Test,
            UUID(test_id),
            organization_id=organization_id,
            related_fields=(
                include(Test.prompt),
                include(Test.requirement),
                include(Test.category),
                include(Test.topic),
            ),
            # Execution reads none of the tags or comment/task/file counts.
            derived_fields=False,
        )
    except ItemDeletedException:
        raise ValueError(f"Test with ID {test_id} has been deleted")
    if not test:
        raise ValueError(f"Test with ID {test_id} not found")

    prompt_content, expected_response = prompt_for_test(test)
    return test, prompt_content, expected_response


def prompt_for_test(test: Test) -> Tuple[str, str]:
    """``(prompt_content, expected_response)`` of a loaded test; empty for multi-turn.

    Raises:
        ValueError: a multi-turn test without a goal, or a single-turn test without a prompt.
    """
    # Import here to avoid circular dependency
    from rhesis.backend.app.constants import TestType
    from rhesis.backend.jobs.execution.modes import get_test_type

    if get_test_type(test) == TestType.MULTI_TURN:
        # Multi-turn tests don't have prompts - they have test_configuration with goal
        if not (test.test_configuration or {}).get("goal"):
            raise ValueError(
                f"Multi-turn test {test.id} has no goal defined in test_configuration. "
                "Multi-turn tests require a 'goal' field in test_configuration."
            )
        return "", ""

    prompt = test.prompt
    if not prompt:
        raise ValueError(
            f"Single-turn test {test.id} has no associated prompt. "
            "Single-turn tests require a prompt."
        )
    return decode_prompt(prompt.content, test.test_metadata), prompt.expected_response or ""


MetricSource = Literal["execution_time", "test_set", "requirement", "none"]


@overload
def get_test_metrics(
    test: Test,
    db: Session,
    organization_id: Optional[str] = None,
    user_id: Optional[str] = None,
    test_set: Optional["TestSet"] = None,
    test_configuration: Optional["TestConfiguration"] = None,
    return_source: Literal[False] = False,
) -> List: ...


@overload
def get_test_metrics(
    test: Test,
    db: Session,
    organization_id: Optional[str] = None,
    user_id: Optional[str] = None,
    test_set: Optional["TestSet"] = None,
    test_configuration: Optional["TestConfiguration"] = None,
    *,
    return_source: Literal[True],
) -> Tuple[List, MetricSource]: ...


def get_test_metrics(
    test: Test,
    db: Session,
    organization_id: Optional[str] = None,
    user_id: Optional[str] = None,
    test_set: Optional["TestSet"] = None,
    test_configuration: Optional["TestConfiguration"] = None,
    return_source: bool = False,
) -> "Union[List, Tuple[List, MetricSource]]":
    """
    Retrieve and validate metrics for a test.

    Metric resolution follows a 3-level override precedence:
    1. Execution-time metrics from test_configuration.attributes["metrics"]
       (highest priority - completely overrides other levels)
    2. Test set metrics - if test_set has associated metrics; a run given versions of a
       test set kept as a file takes the metrics among those. A file can also give metrics
       to one requirement, which judge its tests besides the test set's. The source is then
       "requirement", since the metrics differ between requirements
    3. Requirement metrics - fallback to metrics defined on the test's requirement

    This hierarchy allows:
    - Execution-time metrics for quick validation with specific metrics
    - Garak-imported test sets to use their detector metrics
    - Default requirement-level metrics as fallback

    Note that a configured priority level (e.g. execution-time metrics present in
    test_configuration.attributes) can still fall through to a lower priority if it
    resolves to zero valid metrics (missing/invalid IDs, or every candidate filtered
    out for lacking a class_name). Callers that need to know which level actually won
    (e.g. to decide whether metrics are shared across a batch or vary per test) should
    pass return_source=True rather than inferring it from raw config presence.

    Args:
        test: Test model instance
        db: Database session (needed for RLS context and metric queries)
        organization_id: Organization ID for RLS policies
        user_id: User ID for RLS policies
        test_set: Optional TestSet model instance for metric override
        test_configuration: Optional TestConfiguration for execution-time metric override
        return_source: If True, return (metrics, source) where source is one of
            "execution_time", "test_set", "requirement", or "none".

    Returns:
        List of valid Metric models, or (metrics, source) if return_source is True.
    """
    from rhesis.backend.app.models.metric import Metric

    metrics = []

    # CRITICAL: Set RLS session variables before accessing relationships
    # Without this, the requirement.metrics query will fail or return empty due to RLS policies.
    # Carry the project (from the test, falling back to the test configuration) so the
    # project-scoped metric queries stay visible under fail-closed RLS.
    from rhesis.backend.app.database import bind_scope_to_session

    project_id = ""
    if getattr(test, "project_id", None):
        project_id = str(test.project_id)
    elif test_configuration is not None and getattr(test_configuration, "project_id", None):
        project_id = str(test_configuration.project_id)

    if organization_id or user_id or project_id:
        try:
            bind_scope_to_session(db, organization_id or "", user_id or "", project_id)
        except Exception as e:
            logger.error(f"Failed to set RLS session variables: {e}")

    # Priority 1: Execution-time metrics from test_configuration.attributes["metrics"]
    # These completely override all other metric configurations
    if test_configuration and test_configuration.attributes:
        config_metrics = test_configuration.attributes.get("metrics")
        if config_metrics:
            # Extract metric IDs from the stored configuration
            metric_ids = [m.get("id") for m in config_metrics if m.get("id")]
            if metric_ids:
                # Load metrics from database by IDs
                try:
                    loaded_metrics = (
                        db.query(Metric)
                        .filter(Metric.id.in_([UUID(mid) for mid in metric_ids]))
                        .all()
                    )
                    metrics = [m for m in loaded_metrics if m.class_name]
                    # The run's own targets, read by its plan and its evaluation alike.
                    apply_run_targets(metrics, run_targets(config_metrics))
                    if metrics:
                        logger.debug(
                            f"Using {len(metrics)} execution-time metrics for test {test.id} "
                            f"(overriding test set and requirement metrics)"
                        )
                        return (metrics, "execution_time") if return_source else metrics
                except Exception as e:
                    logger.warning(f"Failed to load execution-time metrics for test {test.id}: {e}")

    # Priority 2: Test set metrics override requirement metrics
    # Queried by ID rather than via test_set.metrics -- callers don't guarantee
    # that many-to-many relationship is eager-loaded on the passed-in test_set.
    if test_set:
        from rhesis.backend.app.services.test_set import (
            REQUIREMENTS_KEY,
            requirement_metric_ids,
            run_versions,
        )

        versions = run_versions(getattr(test_configuration, "attributes", None))
        belongs = (
            Metric.test_sets.any(id=test_set.id)
            if versions is None
            else Metric.id.in_(versions["metrics"])
        )
        in_file = test_set.file_source if versions is None else versions
        source: MetricSource = "test_set"
        if requirement_metric_ids(in_file):
            source = "requirement"
            own = in_file[REQUIREMENTS_KEY].get(str(test.requirement_id)) or []
            belongs = or_(belongs, Metric.id.in_(own))
        ts_metrics = db.query(Metric).filter(belongs).all()
        if ts_metrics:
            metrics = [metric for metric in ts_metrics if metric.class_name]
            if metrics:
                logger.debug(
                    f"Using {len(metrics)} test set metrics for test {test.id} "
                    f"(overriding requirement metrics)"
                )
                invalid_count = len(ts_metrics) - len(metrics)
                if invalid_count > 0:
                    logger.warning(
                        f"Filtered out {invalid_count} test set metrics without class_name "
                        f"for test {test.id}"
                    )
                return (metrics, source) if return_source else metrics

    # Priority 3: Fall back to requirement metrics
    # Queried by ID rather than via test.requirement.metrics for the same reason.
    if test.requirement_id:
        requirement_metrics = get_requirement_metrics(db, test.requirement_id)
        if requirement_metrics:
            metrics = requirement_metrics

    # Return empty list if no valid metrics found (no defaults in SDK)
    if not metrics:
        logger.warning(f"No valid metrics found for test {test.id}, returning empty list")
        return ([], "none") if return_source else []

    return (metrics, "requirement") if return_source else metrics


def get_live_metric_backends(
    db: Session,
    tests: List[Test],
    test_configuration: Optional["TestConfiguration"],
    organization_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> List[str]:
    """Backends of the metrics *tests* resolve to right now, one lookup per requirement."""
    from rhesis.backend.app.services.run_models import metric_backends

    test_set = getattr(test_configuration, "test_set", None)
    metrics: List = []
    seen: set = set()
    for test in tests:
        if test.requirement_id in seen:
            continue
        seen.add(test.requirement_id)
        found, source = get_test_metrics(
            test,
            db,
            organization_id,
            user_id,
            test_set=test_set,
            test_configuration=test_configuration,
            return_source=True,
        )
        metrics.extend(found)
        # Execution-time and test-set metrics are the same for every test.
        if source in ("execution_time", "test_set"):
            break
    return metric_backends(db, metrics)
