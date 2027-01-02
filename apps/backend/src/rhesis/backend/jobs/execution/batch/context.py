"""
Batch execution context: shared data pre-fetched before async execution.

This module owns the ExecutionContext dataclass and the prefetch function
that populates it from a live DB session.  After prefetch, all SQLAlchemy
models are expunged so they can be used safely across threads/coroutines.
"""

import logging
import math
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app.config.settings import (
    PER_TEST_TIMEOUT_FLOOR,
    PER_TEST_TIMEOUT_MARGIN,
    get_job_limit_settings,
)
from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.services.endpoint_report import unreported_targets
from rhesis.backend.app.services.evaluation_settings import (
    resolve_project_evaluation_timeout,
)
from rhesis.backend.app.services.run_models import RunModels, resolve_run_models
from rhesis.backend.app.services.test_interpretation import ContractResolution
from rhesis.backend.jobs.execution.shared import PER_TEST_TIMEOUT_ERROR
from rhesis.backend.metrics.applicability import needs_model
from rhesis.backend.metrics.metric_config import metric_model_to_config
from rhesis.sdk.metrics import MetricConfig

logger = logging.getLogger(__name__)

DEFAULT_BATCH_CONCURRENCY = 10
# Tests scored at once when the run calls its endpoint for fewer: a sequential run scores
# in the background while the next test runs.
MIN_SCORING_CONCURRENCY = 5
# The floor for the per-test limit: multi-turn tests make several endpoint calls, so a
# fast endpoint still gets this much. The margin covers retry backoff around one call;
# metric evaluation runs after the per-test limit, so it needs no room here.
DEFAULT_PER_TEST_TIMEOUT = PER_TEST_TIMEOUT_FLOOR
DEFAULT_INVOKE_MAX_ATTEMPTS = 4
DEFAULT_INVOKE_RETRY_MIN_WAIT = 1.0
DEFAULT_INVOKE_RETRY_MAX_WAIT = 30.0
# Number of recovery passes after the main batch.  Each pass retries tests whose
# failure looks transient (not timeouts, not missing data, not cancellations).
DEFAULT_RECOVERY_ROUNDS = 1


# (option, default, type, floor, JobLimitSettings field holding the ceiling)
_EXECUTION_OPTION_BOUNDS = (
    ("batch_concurrency", DEFAULT_BATCH_CONCURRENCY, int, 1, "max_batch_concurrency"),
    ("per_test_timeout", DEFAULT_PER_TEST_TIMEOUT, int, 1, "max_per_test_timeout"),
    ("invoke_max_attempts", DEFAULT_INVOKE_MAX_ATTEMPTS, int, 1, "max_invoke_attempts"),
    ("invoke_retry_min_wait", DEFAULT_INVOKE_RETRY_MIN_WAIT, float, 0, "max_invoke_retry_wait"),
    ("invoke_retry_max_wait", DEFAULT_INVOKE_RETRY_MAX_WAIT, float, 0, "max_invoke_retry_wait"),
    ("recovery_rounds", DEFAULT_RECOVERY_ROUNDS, int, 0, "max_recovery_rounds"),
)


# Where a run's per_test_timeout came from; the timeout message explains each differently.
PER_TEST_TIMEOUT_DEFAULT = "default"
PER_TEST_TIMEOUT_FROM_ENDPOINT = "endpoint"
PER_TEST_TIMEOUT_EXPLICIT = "execution_options"


def effective_endpoint_timeout(endpoint: Any) -> Optional[float]:
    """How long one invocation of this endpoint may take, or None for a short default.

    The endpoint's own timeout_seconds, else the SDK invoker's default for connector
    endpoints. The REST default (30s) is left out: it never moves the per-test floor.
    """
    from rhesis.backend.app.models.enums import EndpointConnectionType
    from rhesis.backend.app.services.invokers.common.timeouts import SDK_FUNCTION_TIMEOUT

    timeout = getattr(endpoint, "timeout_seconds", None)
    if timeout:
        return float(timeout)
    if getattr(endpoint, "connection_type", None) == EndpointConnectionType.SDK.value:
        return SDK_FUNCTION_TIMEOUT
    return None


def per_test_timeout_for(endpoint_timeout: Optional[float]) -> int:
    """Default per-test limit: one full endpoint invocation plus a margin, at least 1800s.

    Sized to one invocation rather than turns x attempts x timeout, which for a 2h
    endpoint would be a limit no run could ever reach.
    """
    if not endpoint_timeout:
        return DEFAULT_PER_TEST_TIMEOUT
    return max(DEFAULT_PER_TEST_TIMEOUT, math.ceil(endpoint_timeout) + PER_TEST_TIMEOUT_MARGIN)


def resolve_execution_options(
    attrs: Dict[str, Any],
    config_id: str,
    endpoint_timeout: Optional[float] = None,
) -> Dict[str, Any]:
    """Concurrency, timeout and retry options for a run, clamped to the server maxima.

    The values come from the test configuration's attributes, which any caller can set,
    so each is bounded by JobLimitSettings and a clamp is logged rather than refused.
    The BATCH_CONCURRENCY and RECOVERY_ROUNDS env vars are operator overrides and win.
    Without an explicit per_test_timeout, it follows ``endpoint_timeout``.
    """
    limits = get_job_limit_settings()
    options: Dict[str, Any] = {}
    from_attrs: Set[str] = set()
    for key, default, cast, floor, ceiling_field in _EXECUTION_OPTION_BOUNDS:
        if key == "per_test_timeout":
            default = per_test_timeout_for(endpoint_timeout)
        raw = attrs.get(key, default)
        try:
            value = cast(raw)
        except (TypeError, ValueError, OverflowError):
            value = float("nan")
        if value != value:  # NaN, or unparseable above
            logger.warning(f"Ignoring execution option {key}={raw!r} on {config_id}")
            value = default
        elif key in attrs:
            from_attrs.add(key)
        bounded = min(max(value, floor), getattr(limits, ceiling_field))
        if bounded != value:
            logger.warning(f"Execution option {key}={value} clamped to {bounded} on {config_id}")
        options[key] = bounded
    for key, env_var in (
        ("batch_concurrency", "BATCH_CONCURRENCY"),
        ("recovery_rounds", "RECOVERY_ROUNDS"),
    ):
        if os.environ.get(env_var):
            options[key] = int(os.environ[env_var])

    if "per_test_timeout" in from_attrs:
        options["per_test_timeout_source"] = PER_TEST_TIMEOUT_EXPLICIT
    elif per_test_timeout_for(endpoint_timeout) > DEFAULT_PER_TEST_TIMEOUT:
        options["per_test_timeout_source"] = PER_TEST_TIMEOUT_FROM_ENDPOINT
    else:
        options["per_test_timeout_source"] = PER_TEST_TIMEOUT_DEFAULT
    options["endpoint_timeout"] = endpoint_timeout
    if endpoint_timeout and options["per_test_timeout"] < endpoint_timeout:
        logger.warning(
            f"Per-test timeout {options['per_test_timeout']}s on {config_id} is shorter than "
            f"the endpoint's timeout of {endpoint_timeout:g}s"
        )
    return options


def per_test_timeout_error(ctx: "ExecutionContext") -> str:
    """The error recorded for a test stopped by the per-test limit, with how to raise it."""
    limit = ctx.per_test_timeout
    ceiling = get_job_limit_settings().max_per_test_timeout
    message = (
        f"{PER_TEST_TIMEOUT_ERROR} ({limit}s). This limit covers the whole test, "
        "including retries and every turn of a multi-turn test, and is separate from "
        "the endpoint's Timeout setting."
    )
    if limit >= ceiling:
        return f"{message} It is at the server maximum; an admin can raise MAX_PER_TEST_TIMEOUT."
    if ctx.per_test_timeout_source == PER_TEST_TIMEOUT_EXPLICIT:
        return f"{message} It was set by per_test_timeout in the run's execution options."
    floor_reach = DEFAULT_PER_TEST_TIMEOUT - PER_TEST_TIMEOUT_MARGIN
    return (
        f"{message} It is the endpoint's Timeout plus {PER_TEST_TIMEOUT_MARGIN}s, and at "
        f"least {DEFAULT_PER_TEST_TIMEOUT}s. Set the endpoint's Timeout above "
        f"{floor_reach}s to raise it, or set per_test_timeout in the run's execution options."
    )


def timeout_warnings(ctx: "ExecutionContext", test_count: int) -> List[str]:
    """Why some tests in this run may be stopped early by a limit the user didn't set.

    The deadline check only runs once the per-test limit is above the default: at the
    default it assumes every test takes its full 30 minutes, which ordinary runs don't.
    """
    warnings: List[str] = []
    limits = get_job_limit_settings()
    endpoint_timeout = ctx.endpoint_timeout
    if endpoint_timeout and ctx.per_test_timeout < endpoint_timeout:
        warnings.append(
            f"Each test is limited to {ctx.per_test_timeout}s, shorter than the endpoint's "
            f"Timeout of {endpoint_timeout:g}s, so a slow response is cut short. "
            + (
                "The server caps it at MAX_PER_TEST_TIMEOUT."
                if ctx.per_test_timeout >= limits.max_per_test_timeout
                else "It was set by per_test_timeout in the run's execution options."
            )
        )
    if ctx.stored_outputs is not None:
        # A re-score replays stored outputs and never calls the endpoint.
        return warnings
    waves = math.ceil(test_count / max(ctx.batch_concurrency, 1))
    worst_case = waves * ctx.per_test_timeout
    if ctx.per_test_timeout > DEFAULT_PER_TEST_TIMEOUT and worst_case > limits.execution_time_limit:
        warnings.append(
            f"{test_count} tests at {ctx.batch_concurrency} at a time, up to "
            f"{ctx.per_test_timeout}s each, can take {worst_case}s, longer than the "
            f"run time limit of {limits.execution_time_limit}s (EXECUTION_TIME_LIMIT). "
            "Tests still running then are stopped. Split the test set or run more "
            "tests at a time."
        )
    return warnings


@dataclass
class ExecutionContext:
    """Pre-fetched shared data for all tests in a batch.

    A test tried outside a run (``prefetch_single_test``) has no configuration, run or set.
    """

    test_config: Optional[TestConfiguration]
    test_run: Optional[TestRun]
    test_set: Optional[TestSet]
    endpoint: Endpoint
    organization_id: str
    user_id: Optional[str]
    project_id: Optional[str] = None
    execution_model: Any = None
    evaluation_model: Any = None
    # What evaluation work that writes text uses: the evaluation model, or the generation
    # model when that is a decision model (see user_model_utils.text_model_for).
    evaluation_text_model: Any = None
    # SDK MetricConfig objects built while the DB session is open (ORM-safe after close).
    # Shared list used when all tests share the same metrics (Priority 1/2).
    metric_configs: List[MetricConfig] = field(default_factory=list)
    # Per-test metric configs for requirement-mapped metrics (Priority 3) where each
    # test may have a different requirement with different metrics.
    per_test_metric_configs: Dict[str, List[MetricConfig]] = field(default_factory=dict)
    # Judge models for metrics that configure their own `model_id`, resolved while the
    # session is open because metric evaluation runs after it closes. A `None` value
    # records a resolution that was attempted and failed, which is distinct from a
    # `model_id` being absent here entirely; see `prepare_metrics`.
    metric_models: Dict[str, Any] = field(default_factory=dict)
    test_data: Dict[str, Any] = field(default_factory=dict)
    input_files: Dict[str, List] = field(default_factory=dict)
    # Each multi-turn test's evaluation contract, resolved once per run.
    contracts: Dict[str, ContractResolution] = field(default_factory=dict)
    # Tests with attached input files; None (unknown) means look up every test.
    tests_with_files: Optional[Set[str]] = None
    # Set while run_batch runs (batch/writer.py); saves each test on one shared session.
    result_writer: Optional[Any] = None
    # Set while run_batch runs. Interpreting a contract blocks its thread for a whole model
    # call, and the loop's default pool also serves the DNS lookups of endpoint calls.
    preparation_pool: Optional[ThreadPoolExecutor] = None
    # Traces of tests that have no saved result yet, by test. What is left when the tests are
    # over belongs to those that were stopped (batch/persist.py).
    unsaved_traces: Dict[str, List[Any]] = field(default_factory=dict)
    # Tests of the current trial that already have a result; set per trial.
    existing_result_ids: Set[str] = field(default_factory=set)
    existing_by_trial: Dict[int, Set[str]] = field(default_factory=dict)
    trial_index: int = 0
    batch_concurrency: int = DEFAULT_BATCH_CONCURRENCY
    per_test_timeout: int = DEFAULT_PER_TEST_TIMEOUT
    per_test_timeout_source: str = PER_TEST_TIMEOUT_DEFAULT
    endpoint_timeout: Optional[float] = None
    connector_metric_sender: Any = None
    # The targets the endpoint's settings rule out, with their hints; see
    # endpoint_report.unreported_targets.
    unreported_targets: Dict[str, str] = field(default_factory=dict)
    reference_test_run_id: Optional[str] = None
    # A re-score's stored test_output per test, replayed instead of calling the endpoint.
    stored_outputs: Optional[Dict[str, Dict[str, Any]]] = None
    invoke_max_attempts: int = DEFAULT_INVOKE_MAX_ATTEMPTS
    invoke_retry_min_wait: float = DEFAULT_INVOKE_RETRY_MIN_WAIT
    invoke_retry_max_wait: float = DEFAULT_INVOKE_RETRY_MAX_WAIT
    # Celery task ID for cooperative cancellation checks inside the async loop.
    celery_task_id: Optional[str] = None
    # How many recovery passes to run after the main batch (0 = no retries).
    recovery_rounds: int = DEFAULT_RECOVERY_ROUNDS
    # Passes still to come after the current one. With none, a temporary failure is the
    # test's result.
    rounds_left: int = 0
    # Snapshot of test_data taken before the main pass, used to persist error
    # records after the batch for tests that failed without a DB row.
    test_data_snapshot: Dict[str, Any] = field(default_factory=dict)
    # time.monotonic() value after which the run stops starting or continuing tests.
    deadline: Optional[float] = None
    deadline_exceeded: bool = False
    evaluation_timeout: Optional[int] = None

    def get_metric_configs_for_test(self, test_id: str) -> List[MetricConfig]:
        """Return metric configs for a specific test.

        Uses per-test configs when available (requirement-mapped metrics),
        otherwise falls back to the shared list (test_set / execution-time).
        """
        if self.per_test_metric_configs:
            return self.per_test_metric_configs.get(test_id, [])
        return self.metric_configs

    @property
    def scoring_concurrency(self) -> int:
        """How many tests are scored at once."""
        return max(self.batch_concurrency, MIN_SCORING_CONCURRENCY)

    @property
    def has_metrics(self) -> bool:
        """True if any test has metric configs to evaluate."""
        return bool(self.metric_configs) or bool(self.per_test_metric_configs)


def _all_configs(
    metric_configs: List[MetricConfig], per_test_metric_configs: Dict[str, List[MetricConfig]]
) -> List[MetricConfig]:
    """Every metric config in the batch, shared and per-test."""
    return [*metric_configs, *(c for configs in per_test_metric_configs.values() for c in configs)]


def _convert_metrics(metrics: List[Any], label: str) -> List[MetricConfig]:
    """The metrics as configs, which stay readable once the session is closed."""
    configs = []
    for metric in metrics:
        try:
            configs.append(metric_model_to_config(metric))
        except Exception as e:
            logger.warning(
                f"Failed to convert metric {getattr(metric, 'id', '?')} "
                f"to MetricConfig for {label}: {e}"
            )
    return configs


def _connector_metric_sender(endpoint: Endpoint, organization_id: str) -> Any:
    from rhesis.backend.app.services.connector.metric_sender import build_connector_metric_sender

    try:
        return build_connector_metric_sender(
            str(endpoint.project_id) if endpoint.project_id else None,
            endpoint.environment,
            organization_id,
        )
    except Exception as e:
        logger.warning(f"Failed to build connector metric sender: {e}")
        return None


def _resolve_metric_judge_models(
    session: Session,
    organization_id: Optional[str],
    metric_configs: List[MetricConfig],
    per_test_metric_configs: Dict[str, List[MetricConfig]],
) -> Dict[str, Any]:
    """Resolve every distinct per-metric judge `model_id` in the batch, once each.

    Deduped by `model_id` so a model shared by many metrics (or by many tests
    sharing a requirement) costs one lookup rather than one per metric. Failures are
    recorded as a `None` value rather than omitted, so the evaluator can tell
    "tried and failed" from "never attempted" and warn accordingly.
    """
    from rhesis.backend.app.quota.enforcement import QuotaExceededError
    from rhesis.backend.metrics.strategies.local import _resolve_metric_model

    resolved: Dict[str, Any] = {}
    for config in _all_configs(metric_configs, per_test_metric_configs):
        model_id = (config.parameters or {}).get("model_id")
        if not model_id or model_id in resolved:
            continue
        try:
            resolved[model_id] = _resolve_metric_model(
                model_id, session, organization_id, config.name or config.class_name
            )
        except QuotaExceededError as exceeded:
            # Kept, so only the metrics using this model are refused.
            resolved[model_id] = exceeded

    if resolved:
        failed = [
            mid
            for mid, model in resolved.items()
            if model is None or isinstance(model, QuotaExceededError)
        ]
        logger.info(
            f"Pre-resolved {len(resolved) - len(failed)}/{len(resolved)} per-metric judge models"
        )
    return resolved


def _resolve_text_model(session: Session, user_id: Optional[str], evaluation_model: Any) -> Any:
    """The evaluation text model, or None when it can't be resolved (metrics then refuse)."""
    from rhesis.backend.app.utils.user_model_utils import text_model_for

    try:
        return text_model_for(session, user_id, evaluation_model)
    except Exception as e:
        logger.warning(f"Failed to resolve a text model for evaluation: {e}")
        return None


def _prefetch_tests(
    session: Session, tests: List[Test], organization_id: str
) -> Tuple[Dict[str, Any], Set[str]]:
    """Each runnable test's data, and which tests have input files, in two queries.

    A test that is gone or fails its prompt check is logged and left out, as before.
    """
    from rhesis.backend.app.crud.file import entity_ids_with_files
    from rhesis.backend.app.models.requirement import Requirement
    from rhesis.backend.app.utils.query_utils import QueryBuilder, include
    from rhesis.backend.jobs.execution.executors.data import prompt_for_test

    test_ids = [test.id for test in tests]
    if not test_ids:
        return {}, set()
    loaded = {
        str(test.id): test
        for test in QueryBuilder(session, Test)
        .with_organization_filter(organization_id)
        .with_custom_filter(lambda q: q.filter(Test.id.in_(test_ids)))
        .with_related(
            include(Test.prompt),
            include(Test.requirement, Requirement.metrics),
            # test_type decides how each test runs; loaded before the
            # tests are expunged.
            include(Test.test_type),
            include(Test.category),
            include(Test.topic),
        )
        .all()
    }

    test_data: Dict[str, Any] = {}
    for test_id in map(str, test_ids):
        test = loaded.get(test_id)
        if test is None:
            logger.error(f"Failed to pre-fetch test {test_id}: not found or deleted")
            continue
        try:
            prompt_content, expected_response = prompt_for_test(test)
        except ValueError as e:
            logger.error(f"Failed to pre-fetch test {test_id}: {e}")
            continue
        test_data[test_id] = {
            "test": test,
            "prompt_content": prompt_content,
            "expected_response": expected_response,
        }
    return test_data, entity_ids_with_files(session, "Test", [t.id for t in loaded.values()])


def prefetch_execution_context(
    session: Session,
    test_config: TestConfiguration,
    test_run: TestRun,
    tests: List[Test],
    reference_test_run_id: Optional[str] = None,
) -> ExecutionContext:
    """Pre-fetch all shared data in a single session before async execution."""
    from rhesis.backend.app.crud import endpoint as endpoint_crud
    from rhesis.backend.app.database import bind_scope_to_session
    from rhesis.backend.app.services.test_set import get_test_set
    from rhesis.backend.jobs.execution.executors.data import get_test_metrics

    organization_id = str(test_config.organization_id) if test_config.organization_id else ""
    user_id = str(test_config.user_id) if test_config.user_id else None
    # Carry the project so project filtering / stamping applies. Without it this
    # would wipe the project GUC set by BaseJob.get_db_session() and the batch
    # would lose access to its project-scoped rows under fail-closed RLS.
    project_id = str(test_config.project_id) if test_config.project_id else ""

    bind_scope_to_session(session, organization_id, user_id or "", project_id)

    evaluation_timeout = resolve_project_evaluation_timeout(
        session,
        project_id or None,
    )

    # get_test_set/get_endpoint raise ItemDeletedException for a soft-deleted
    # row; it's in BaseTask.dont_autoretry_for, so this fails the task
    # immediately instead of retrying against a row that will never come back.
    test_set = get_test_set(session, str(test_config.test_set_id), organization_id)

    endpoint = endpoint_crud.get_endpoint(
        session,
        test_config.endpoint_id,
        organization_id,
        user_id,
        project_id=project_id or None,
    )
    if not endpoint:
        raise UserFacingValueError(f"Endpoint {test_config.endpoint_id} not found")

    # Prime auth token
    from rhesis.backend.app.services.invokers.auth.manager import AuthenticationManager

    auth_manager = AuthenticationManager()
    try:
        auth_manager.get_valid_token(session, endpoint)
    except Exception as e:
        logger.warning(f"Failed to prime auth token: {e}")

    attrs = test_config.attributes or {}

    # Every test with what execution reads, in one query; the per-test checks below and
    # get_test_metrics use these instances instead of loading each test again.
    test_data, tests_with_files = _prefetch_tests(session, tests, organization_id)

    # Pre-fetch metrics: convert ORM -> MetricConfig before session closes.  Async
    # evaluation runs after session.close(); detached Metric rows would raise on
    # lazy loads (e.g. backend_type) in metric_model_to_config.
    #
    # Metric resolution follows a 3-level priority (see executors/data.py):
    #   P1 execution-time, P2 test-set, P3 requirement.
    # P1 and P2 come from shared config (test_configuration.attributes / test_set.metrics)
    # and resolve identically for every test, so a single resolution is correct — but
    # only when one of them actually wins. get_test_metrics() can fall through past a
    # *configured* P1/P2 to P3 if it resolves to zero valid metrics (missing/invalid IDs,
    # or every candidate filtered out for lacking a class_name), and that fallback can
    # differ per test. So resolve the sample test first and branch on the priority that
    # actually won, not on whether P1/P2 config is merely present.
    metric_configs: List[MetricConfig] = []
    per_test_metric_configs: Dict[str, List[MetricConfig]] = {}

    try:
        from rhesis.backend.jobs.execution.executors.metrics import (
            prepare_metric_configs,
        )

        sample_test = tests[0] if tests else None
        if sample_test:
            sample_metrics, sample_source = get_test_metrics(
                sample_test,
                session,
                organization_id,
                user_id,
                test_set=test_set,
                test_configuration=test_config,
                return_source=True,
            )
        else:
            sample_metrics, sample_source = [], "none"

        if sample_source in ("execution_time", "test_set"):
            # P1 / P2 actually won: shared config, safe to reuse for every test.
            models = prepare_metric_configs(sample_metrics, str(sample_test.id))
            metric_configs = _convert_metrics(models, f"test {sample_test.id}")
        else:
            # P3 (or no metrics at all) — resolution can differ per test since each
            # test may belong to a different requirement. Cache by requirement_id so tests
            # sharing a requirement don't each re-query get_requirement_metrics() (N+1).
            metrics_by_requirement_id: Dict[Any, List] = {
                sample_test.requirement_id: sample_metrics
            }
            for test in tests:
                tid = str(test.id)
                if test is sample_test:
                    metrics = sample_metrics
                elif test.requirement_id in metrics_by_requirement_id:
                    metrics = metrics_by_requirement_id[test.requirement_id]
                else:
                    metrics = get_test_metrics(
                        test,
                        session,
                        organization_id,
                        user_id,
                        test_set=test_set,
                        test_configuration=test_config,
                    )
                    metrics_by_requirement_id[test.requirement_id] = metrics
                models = prepare_metric_configs(metrics, tid)
                per_test_metric_configs[tid] = _convert_metrics(models, f"test {tid}")
    except Exception as e:
        logger.warning(f"Failed to pre-fetch metrics: {e}")

    # Builds only the models this run uses (app/services/run_models.py). After the tests
    # and metrics are loaded, so one edited since dispatch still gets its model.
    from rhesis.backend.jobs.execution.modes import is_multi_turn_test

    run_models = resolve_run_models(
        session,
        test_config,
        test_run,
        replay=bool(reference_test_run_id),
        live_backends=[
            getattr(config.backend, "value", config.backend)
            for config in _all_configs(metric_configs, per_test_metric_configs)
            if needs_model(config)
        ],
        live_multi_turn=any(is_multi_turn_test(td["test"]) for td in test_data.values()),
    )
    evaluation_text_model = _resolve_text_model(session, user_id, run_models.evaluation)

    # Resolve per-metric judge models now, while the session is still open. Metric
    # evaluation happens after session.close(), so a `model_id` left unresolved here
    # cannot be honoured later and the metric would quietly fall back to the default
    # judge instead of the model the user picked.
    metric_models = _resolve_metric_judge_models(
        session, organization_id, metric_configs, per_test_metric_configs
    )

    # Batch check existing results
    existing_by_trial: Dict[int, Set[str]] = {}
    try:
        from rhesis.backend.app.models.test_result import TestResult

        existing = (
            session.query(TestResult.test_id, TestResult.trial_index)
            .filter(
                TestResult.test_run_id == test_run.id,
                TestResult.test_configuration_id == test_config.id,
                TestResult.deleted_at.is_(None),
            )
            .all()
        )
        for row in existing:
            existing_by_trial.setdefault(row.trial_index, set()).add(str(row.test_id))
    except Exception as e:
        logger.warning(f"Failed to batch-check existing results: {e}")

    stored_outputs = None
    if reference_test_run_id:
        from rhesis.backend.app.crud.test_result import get_stored_outputs_for_run

        stored_outputs = get_stored_outputs_for_run(session, reference_test_run_id, organization_id)

    connector_metric_sender = _connector_metric_sender(endpoint, organization_id)
    project_id = str(endpoint.project_id) if endpoint.project_id else None

    execution_options = resolve_execution_options(
        attrs, str(test_config.id), effective_endpoint_timeout(endpoint)
    )

    unreported = unreported_targets(endpoint)

    # Expunge models for safe cross-context use
    session.expunge(endpoint)
    session.expunge(test_config)
    session.expunge(test_run)
    session.expunge(test_set)
    for td in test_data.values():
        try:
            session.expunge(td["test"])
        except Exception:
            pass

    return ExecutionContext(
        test_config=test_config,
        test_run=test_run,
        test_set=test_set,
        endpoint=endpoint,
        organization_id=organization_id,
        user_id=user_id,
        project_id=project_id,
        execution_model=run_models.execution,
        evaluation_model=run_models.evaluation,
        evaluation_text_model=evaluation_text_model,
        evaluation_timeout=evaluation_timeout,
        metric_configs=metric_configs,
        per_test_metric_configs=per_test_metric_configs,
        metric_models=metric_models,
        test_data=test_data,
        tests_with_files=tests_with_files,
        existing_result_ids=existing_by_trial.get(0, set()),
        existing_by_trial=existing_by_trial,
        connector_metric_sender=connector_metric_sender,
        unreported_targets=unreported,
        reference_test_run_id=reference_test_run_id,
        stored_outputs=stored_outputs,
        **execution_options,
    )


def prefetch_single_test(
    session: Session,
    test: Any,
    endpoint: Endpoint,
    organization_id: str,
    user_id: str,
    run_models: RunModels,
    metrics: List[Any],
) -> ExecutionContext:
    """The context to run one test outside a run, with nothing left to read.

    The endpoint is called once and there is no recovery round: a client is waiting. *test*
    may be an inline one without a row, so its contract is resolved from the object itself.
    """
    from rhesis.backend.app.services.endpoint.files import load_test_files
    from rhesis.backend.app.services.invokers.auth.manager import AuthenticationManager
    from rhesis.backend.app.services.test_interpretation import resolve_multi_turn_contract
    from rhesis.backend.jobs.execution.executors.metrics import prepare_metric_configs
    from rhesis.backend.jobs.execution.modes import is_multi_turn_test

    test_id = str(test.id)
    project_id = str(endpoint.project_id) if endpoint.project_id else None
    AuthenticationManager.prefetch_token(session, endpoint)

    text_model = _resolve_text_model(session, user_id, run_models.evaluation)
    contracts = {}
    if is_multi_turn_test(test) and run_models.execution:
        contracts[test_id] = resolve_multi_turn_contract(
            session, test, user_id, text_model or run_models.evaluation
        )

    configs: List[MetricConfig] = []
    if metrics:
        configs = _convert_metrics(prepare_metric_configs(metrics, test_id), f"test {test_id}")

    context = ExecutionContext(
        test_config=None,
        test_run=None,
        test_set=None,
        endpoint=endpoint,
        organization_id=organization_id,
        user_id=user_id,
        project_id=project_id,
        execution_model=run_models.execution,
        evaluation_model=run_models.evaluation,
        evaluation_text_model=text_model,
        evaluation_timeout=resolve_project_evaluation_timeout(session, project_id),
        metric_configs=configs,
        metric_models=_resolve_metric_judge_models(session, organization_id, configs, {}),
        input_files={test_id: load_test_files(session, test.id, organization_id)},
        contracts=contracts,
        connector_metric_sender=_connector_metric_sender(endpoint, organization_id),
        unreported_targets=unreported_targets(endpoint),
        invoke_max_attempts=1,
        recovery_rounds=0,
    )
    session.expunge(endpoint)
    return context
