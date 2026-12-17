"""What every play of a run shares, pre-fetched before the async loop starts.

This module owns the ExecutionContext dataclass and the prefetch function
that populates it from a live DB session.  After prefetch, all SQLAlchemy
models are expunged so they can be used safely across threads/coroutines.
"""

import logging
import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app.config.settings import (
    PER_TEST_TIMEOUT_FLOOR,
    PER_TEST_TIMEOUT_MARGIN,
    get_job_limit_settings,
)
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.services.endpoint_report import unreported_targets
from rhesis.backend.app.services.run_config import run_config_of
from rhesis.backend.app.services.run_models import metric_backends, resolve_run_models
from rhesis.backend.jobs.enums import ExecutionMode
from rhesis.backend.jobs.execution.shared import PER_TEST_TIMEOUT_ERROR
from rhesis.sdk.metrics import MetricConfig

logger = logging.getLogger(__name__)

DEFAULT_BATCH_CONCURRENCY = 10
# The floor for the per-test limit: conversations make several endpoint calls, so a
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


def execution_mode(test_run: TestRun) -> ExecutionMode:
    """The run's execution mode; Parallel when it names none or an unknown one."""
    mode = run_config_of(test_run).get("execution_mode", ExecutionMode.PARALLEL)
    try:
        return ExecutionMode(mode)
    except ValueError:
        logger.warning(f"Invalid execution_mode {mode!r} on test run {test_run.id}, using Parallel")
        return ExecutionMode.PARALLEL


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
    run_id: str,
    endpoint_timeout: Optional[float] = None,
) -> Dict[str, Any]:
    """Concurrency, timeout and retry options for a run, clamped to the server maxima.

    The values come from the run's settings, which any caller can set,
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
            logger.warning(f"Ignoring execution option {key}={raw!r} on {run_id}")
            value = default
        elif key in attrs:
            from_attrs.add(key)
        bounded = min(max(value, floor), getattr(limits, ceiling_field))
        if bounded != value:
            logger.warning(f"Execution option {key}={value} clamped to {bounded} on {run_id}")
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
            f"Per-test timeout {options['per_test_timeout']}s on {run_id} is shorter than "
            f"the endpoint's timeout of {endpoint_timeout:g}s"
        )
    return options


def per_test_timeout_error(ctx: "ExecutionContext") -> str:
    """The error recorded for a test stopped by the per-test limit, with how to raise it."""
    limit = ctx.per_test_timeout
    ceiling = get_job_limit_settings().max_per_test_timeout
    message = (
        f"{PER_TEST_TIMEOUT_ERROR} ({limit}s). This limit covers the whole test, "
        "including retries and every turn of a conversation, and is separate from "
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
    waves = math.ceil(test_count / max(ctx.batch_concurrency, 1))
    worst_case = waves * ctx.per_test_timeout
    if ctx.per_test_timeout > DEFAULT_PER_TEST_TIMEOUT and worst_case > limits.execution_time_limit:
        warnings.append(
            f"{test_count} tests at {ctx.batch_concurrency} at a time, up to "
            f"{ctx.per_test_timeout}s each, can take {worst_case}s, longer than the "
            f"run time limit of {limits.execution_time_limit}s (EXECUTION_TIME_LIMIT). "
            "Tests still running then are stopped. Split the test set or raise "
            "batch_concurrency."
        )
    return warnings


@dataclass
class ExecutionContext:
    """Pre-fetched shared data for every play of a run."""

    test_run: TestRun
    test_set: TestSet
    endpoint: Endpoint
    organization_id: str
    user_id: Optional[str]
    project_id: Optional[str] = None
    execution_model: Any = None
    evaluation_model: Any = None
    # What evaluation work that writes text uses: the evaluation model, or the generation
    # model when that is a decision model (see user_model_utils.text_model_for).
    evaluation_text_model: Any = None
    # Each test's MetricConfigs, built while the DB session is open (ORM-safe after close).
    per_test_metric_configs: Dict[str, List[MetricConfig]] = field(default_factory=dict)
    # Judge models for metrics that configure their own `model_id`, resolved while the
    # session is open because metric evaluation runs after it closes. A `None` value
    # records a resolution that was attempted and failed, which is distinct from a
    # `model_id` being absent here entirely; see `prepare_metrics`.
    metric_models: Dict[str, Any] = field(default_factory=dict)
    test_data: Dict[str, Any] = field(default_factory=dict)
    input_files: Dict[str, List] = field(default_factory=dict)
    # Simulated tests' contracts that need no interpreting, and the interpretations in flight.
    contracts: Dict[str, Any] = field(default_factory=dict)
    contract_tasks: Dict[str, Any] = field(default_factory=dict)
    # Tests with attached input files; None (unknown) means look up every test.
    tests_with_files: Optional[Set[str]] = None
    # Set while the loop runs (engine/writer.py); saves each play on one shared session.
    result_writer: Optional[Any] = None
    # (test_id, repeat_index) of the plays that already have a result: a retried job skips them.
    existing: Set[Tuple[str, int]] = field(default_factory=set)
    # Plays at once; 1 in sequential mode.
    batch_concurrency: int = DEFAULT_BATCH_CONCURRENCY
    per_test_timeout: int = DEFAULT_PER_TEST_TIMEOUT
    per_test_timeout_source: str = PER_TEST_TIMEOUT_DEFAULT
    endpoint_timeout: Optional[float] = None
    connector_metric_sender: Any = None
    # The targets the endpoint's settings rule out, with their hints; see
    # endpoint_report.unreported_targets.
    unreported_targets: Dict[str, str] = field(default_factory=dict)
    invoke_max_attempts: int = DEFAULT_INVOKE_MAX_ATTEMPTS
    invoke_retry_min_wait: float = DEFAULT_INVOKE_RETRY_MIN_WAIT
    invoke_retry_max_wait: float = DEFAULT_INVOKE_RETRY_MAX_WAIT
    # Celery task ID for cooperative cancellation checks inside the async loop.
    celery_task_id: Optional[str] = None
    # How many recovery passes to run after the main pass (0 = no retries).
    recovery_rounds: int = DEFAULT_RECOVERY_ROUNDS
    # time.monotonic() value after which the run stops starting or continuing tests.
    deadline: Optional[float] = None
    deadline_exceeded: bool = False
    # Set when the run was revoked mid-flight.
    cancelled: bool = False

    def get_metric_configs_for_test(self, test_id: str) -> List[MetricConfig]:
        return self.per_test_metric_configs.get(test_id, [])

    @property
    def has_metrics(self) -> bool:
        """True if any test has metric configs to evaluate."""
        return any(self.per_test_metric_configs.values())


def _all_configs(per_test_metric_configs: Dict[str, List[MetricConfig]]) -> List[MetricConfig]:
    """Every metric config in the batch."""
    return [c for configs in per_test_metric_configs.values() for c in configs]


def _resolve_metric_judge_models(
    session: Session,
    organization_id: Optional[str],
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
    for config in _all_configs(per_test_metric_configs):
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

    A test that is gone is logged and left out.
    """
    from rhesis.backend.app.crud.file import entity_ids_with_files
    from rhesis.backend.app.models.requirement import Requirement
    from rhesis.backend.app.utils.query_utils import QueryBuilder, include

    test_ids = [test.id for test in tests]
    if not test_ids:
        return {}, set()
    loaded = {
        str(test.id): test
        for test in QueryBuilder(session, Test)
        .with_organization_filter(organization_id)
        .with_custom_filter(lambda q: q.filter(Test.id.in_(test_ids)))
        .with_related(
            include(Test.requirement, Requirement.metrics),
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
        test_data[test_id] = {"test": test}
    return test_data, entity_ids_with_files(session, "Test", [t.id for t in loaded.values()])


def _stored_contracts(test_data: Dict[str, Any]) -> Dict[str, Any]:
    """Each simulated test's contract when it is current; a stale one is interpreted later."""
    from rhesis.backend.jobs.execution.conversation import stored_resolution

    contracts = {}
    for test_id, data in test_data.items():
        if data["test"].simulate:
            resolution = stored_resolution(data["test"])
            if resolution is not None:
                contracts[test_id] = resolution
    return contracts


def _existing_plays(session: Session, test_run: TestRun) -> Set[Tuple[str, int]]:
    """The plays a retried job already finished, as (test_id, repeat_index)."""
    from rhesis.backend.app.models.test_result import TestResult

    try:
        rows = session.query(TestResult.test_id, TestResult.repeat_index).filter(
            TestResult.test_run_id == test_run.id,
            TestResult.deleted_at.is_(None),
        )
        return {(str(row.test_id), row.repeat_index) for row in rows}
    except Exception as e:
        logger.warning(f"Failed to check existing results: {e}")
        return set()


def prefetch_execution_context(
    session: Session,
    test_run: TestRun,
    tests: List[Test],
) -> ExecutionContext:
    """Pre-fetch all shared data in a single session before the async loop."""
    from rhesis.backend.app.crud import endpoint as endpoint_crud
    from rhesis.backend.app.database import bind_scope_to_session
    from rhesis.backend.app.services.test_set import get_test_set

    organization_id = str(test_run.organization_id) if test_run.organization_id else ""
    user_id = str(test_run.user_id) if test_run.user_id else None
    # Carry the project so project filtering / stamping applies. Without it this
    # would wipe the project GUC set by BaseJob.get_db_session() and the batch
    # would lose access to its project-scoped rows under fail-closed RLS.
    project_id = str(test_run.project_id) if test_run.project_id else ""

    bind_scope_to_session(session, organization_id, user_id or "", project_id)

    # get_test_set/get_endpoint raise ItemDeletedException for a soft-deleted
    # row; it's in BaseTask.dont_autoretry_for, so this fails the task
    # immediately instead of retrying against a row that will never come back.
    test_set = get_test_set(session, str(test_run.test_set_id), organization_id)

    endpoint = endpoint_crud.get_endpoint(
        session,
        test_run.endpoint_id,
        organization_id,
        user_id,
        project_id=project_id or None,
    )
    if not endpoint:
        raise ValueError(f"Endpoint {test_run.endpoint_id} not found")

    # Prime auth token
    from rhesis.backend.app.services.invokers.auth.manager import AuthenticationManager

    auth_manager = AuthenticationManager()
    try:
        auth_manager.get_valid_token(session, endpoint)
    except Exception as e:
        logger.warning(f"Failed to prime auth token: {e}")

    attrs = test_run.run_config or {}

    # Every test with what execution reads, in one query; the per-test checks below and
    # the metric scopes use these instances instead of loading each test again.
    test_data, tests_with_files = _prefetch_tests(session, tests, organization_id)

    # Each test's MetricConfigs, built before the session closes: async evaluation runs
    # after session.close(), where detached Metric rows would raise on lazy loads.
    per_test_metric_configs: Dict[str, List[MetricConfig]] = {}
    # The metrics that can judge some test, by ref: their backends decide the models built.
    judging: Dict[str, Any] = {}
    try:
        from rhesis.backend.app.services.metric_scope import MetricScopes

        scopes = MetricScopes(session, organization_id, user_id, test_set, test_run)
        for td in test_data.values():
            test = td["test"]
            per_test_metric_configs[str(test.id)] = scopes.configs(test)
            for scoped in scopes.applying(test):
                judging.setdefault(scoped.ref, scoped.subject)
    except Exception as e:
        logger.warning(f"Failed to pre-fetch metrics: {e}")
    finally:
        # Resolving a test's metrics binds its project; the run's scope stays bound.
        bind_scope_to_session(session, organization_id, user_id or "", project_id)

    # Builds only the models this run uses (app/services/run_models.py). After the tests
    # and metrics are loaded, so one edited since dispatch still gets its model.
    run_models = resolve_run_models(
        session,
        test_run,
        live_backends=metric_backends(session, judging.values()),
        live_simulates=any(td["test"].simulate for td in test_data.values()),
    )
    evaluation_text_model = _resolve_text_model(session, user_id, run_models.evaluation)

    # Resolve per-metric judge models now, while the session is still open. Metric
    # evaluation happens after session.close(), so a `model_id` left unresolved here
    # cannot be honoured later and the metric would quietly fall back to the default
    # judge instead of the model the user picked.
    metric_models = _resolve_metric_judge_models(session, organization_id, per_test_metric_configs)

    existing = _existing_plays(session, test_run)
    contracts = _stored_contracts(test_data)

    sender = None
    try:
        from rhesis.backend.jobs.execution.evaluation import connector_metric_sender

        project_id = str(endpoint.project_id) if endpoint.project_id else None
        sender = connector_metric_sender(project_id, endpoint.environment, organization_id)
    except Exception as e:
        logger.warning(f"Failed to build connector metric sender: {e}")

    execution_options = resolve_execution_options(
        attrs, str(test_run.id), effective_endpoint_timeout(endpoint)
    )
    if execution_mode(test_run) is ExecutionMode.SEQUENTIAL:
        execution_options["batch_concurrency"] = 1

    unreported = unreported_targets(endpoint)

    # Expunge models for safe cross-context use
    session.expunge(endpoint)
    session.expunge(test_run)
    session.expunge(test_set)
    for td in test_data.values():
        try:
            session.expunge(td["test"])
        except Exception:
            pass

    return ExecutionContext(
        test_run=test_run,
        test_set=test_set,
        endpoint=endpoint,
        organization_id=organization_id,
        user_id=user_id,
        project_id=project_id,
        execution_model=run_models.execution,
        evaluation_model=run_models.evaluation,
        evaluation_text_model=evaluation_text_model,
        per_test_metric_configs=per_test_metric_configs,
        metric_models=metric_models,
        test_data=test_data,
        tests_with_files=tests_with_files,
        existing=existing,
        contracts=contracts,
        connector_metric_sender=sender,
        unreported_targets=unreported,
        **execution_options,
    )
