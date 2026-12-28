"""What every play of a run shares, pre-fetched in one session before the loop; the models
in it are expunged, so plays read them from any thread."""

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app.crud.test_run import planned_metrics_by_test
from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.services.endpoint_report import unreported_targets
from rhesis.backend.app.services.evaluation_settings import resolve_project_evaluation_timeout
from rhesis.backend.app.services.run_models import metric_backends, resolve_run_models
from rhesis.backend.jobs.enums import ExecutionMode
from rhesis.backend.jobs.execution.engine.limits import (
    DEFAULT_BATCH_CONCURRENCY,
    DEFAULT_INVOKE_MAX_ATTEMPTS,
    DEFAULT_INVOKE_RETRY_MAX_WAIT,
    DEFAULT_INVOKE_RETRY_MIN_WAIT,
    DEFAULT_PER_TEST_TIMEOUT,
    DEFAULT_RECOVERY_ROUNDS,
    PER_TEST_TIMEOUT_DEFAULT,
    effective_endpoint_timeout,
    resolve_execution_options,
)
from rhesis.sdk.metrics import MetricConfig

logger = logging.getLogger(__name__)


@dataclass
class ExecutionContext:
    """Pre-fetched shared data for every play of a run."""

    test_run: TestRun
    endpoint: Endpoint
    organization_id: str
    user_id: Optional[str]
    project_id: Optional[str] = None
    execution_model: Any = None
    evaluation_model: Any = None
    # What evaluation work that writes text uses: the evaluation model, or the generation
    # model when that is a decision model (see user_model_utils.text_model_for).
    evaluation_text_model: Any = None
    # Each test's MetricConfigs, built while the session is open.
    per_test_metric_configs: Dict[str, List[MetricConfig]] = field(default_factory=dict)
    # Judge models of metrics with their own `model_id`; None for one that failed to resolve.
    metric_models: Dict[str, Any] = field(default_factory=dict)
    test_data: Dict[str, Test] = field(default_factory=dict)
    # Each test's input files: [] for one with none, absent until loaded for one with some.
    input_files: Dict[str, List] = field(default_factory=dict)
    # Simulated tests' contracts that need no interpreting, and the interpretations in flight.
    contracts: Dict[str, Any] = field(default_factory=dict)
    contract_tasks: Dict[str, Any] = field(default_factory=dict)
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
    # Seconds a play's judging may take: the project's setting, else the server's.
    evaluation_timeout: Optional[int] = None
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
    # Each test's test_has_planned_metrics, read once for the run.
    planned_metrics: Dict[str, Optional[bool]] = field(default_factory=dict)
    # Left-out metrics already on the run, so a play adds only new ones.
    left_out_known: Set[str] = field(default_factory=set)
    # Set by run_loop: what every play uses.
    penelope_agent: Any = None
    evaluator: Any = None
    on_emit: Any = None
    on_test_phase: Any = None

    @property
    def has_metrics(self) -> bool:
        """True if any test has metric configs to evaluate."""
        return any(self.per_test_metric_configs.values())


def _all_configs(per_test_metric_configs: Dict[str, List[MetricConfig]]) -> List[MetricConfig]:
    """Every metric config in the batch."""
    return [c for configs in per_test_metric_configs.values() for c in configs]


def resolve_metric_judge_models(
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
) -> Tuple[Dict[str, Test], Dict[str, List]]:
    """Each runnable test, and ``[]`` input files for those with none, in two queries. A test
    that is gone is logged and left out."""
    from rhesis.backend.app.crud.file import entity_ids_with_files
    from rhesis.backend.app.models.requirement import Requirement
    from rhesis.backend.app.utils.query_utils import QueryBuilder, include

    test_ids = [test.id for test in tests]
    if not test_ids:
        return {}, {}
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

    test_data: Dict[str, Test] = {}
    for test_id in map(str, test_ids):
        if test_id not in loaded:
            logger.error(f"Failed to pre-fetch test {test_id}: not found or deleted")
            continue
        test_data[test_id] = loaded[test_id]
    with_files = entity_ids_with_files(session, "Test", [t.id for t in test_data.values()])
    return test_data, {test_id: [] for test_id in test_data if test_id not in with_files}


def _stored_contracts(test_data: Dict[str, Test]) -> Dict[str, Any]:
    """Each simulated test's contract when it is current; a stale one is interpreted later."""
    from rhesis.backend.jobs.execution.conversation import stored_resolution

    contracts = {}
    for test_id, test in test_data.items():
        if test.simulate:
            resolution = stored_resolution(test)
            if resolution is not None:
                contracts[test_id] = resolution
    return contracts


def finished_plays(session: Session, test_run: TestRun) -> Set[Tuple[str, int]]:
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


def _metric_configs(
    session: Session,
    test_run: TestRun,
    test_set: Any,
    test_data: Dict[str, Test],
    scope: Tuple[str, str, str],
) -> Tuple[Dict[str, List[MetricConfig]], Dict[str, Any]]:
    """Each test's metric configs, built now because evaluation runs after the session closes,
    and the metrics that judge some test, whose backends decide the models built."""
    from rhesis.backend.app.database import bind_scope_to_session
    from rhesis.backend.app.services.metric_scope import MetricScopes

    organization_id, user_id, project_id = scope
    configs: Dict[str, List[MetricConfig]] = {}
    judging: Dict[str, Any] = {}
    try:
        scopes = MetricScopes(session, organization_id, user_id or None, test_set, test_run)
        scopes.load_requirement_metrics(test_data.values())
        scopes.load_attached_metrics(test_data.values())
        for test_id, test in test_data.items():
            scoped = scopes.for_test(test)
            configs[test_id] = scopes.configs(test, scoped)
            for applying in scopes.applying(test, scoped):
                judging.setdefault(applying.ref, applying.subject)
    except Exception as e:
        logger.warning(f"Failed to pre-fetch metrics: {e}")
    finally:
        # Resolving a test's metrics binds its project; the run's scope stays bound.
        bind_scope_to_session(session, *scope)
    return configs, judging


def _metric_sender(project_id: str, endpoint: Endpoint, organization_id: str) -> Any:
    from rhesis.backend.app.services.connector.metric_sender import connector_metric_sender

    try:
        return connector_metric_sender(project_id or None, endpoint.environment, organization_id)
    except Exception as e:
        logger.warning(f"Failed to build connector metric sender: {e}")
        return None


def _prime_auth(session: Session, endpoint: Endpoint) -> None:
    from rhesis.backend.app.services.invokers.auth.manager import AuthenticationManager

    try:
        AuthenticationManager().get_valid_token(session, endpoint)
    except Exception as e:
        logger.warning(f"Failed to prime auth token: {e}")


def prefetch_execution_context(
    session: Session,
    test_run: TestRun,
    tests: List[Test],
    mode: ExecutionMode = ExecutionMode.PARALLEL,
    test_set: Any = None,
) -> ExecutionContext:
    """Pre-fetch all shared data in a single session before the async loop. ``test_set`` is
    the run's, when the caller already loaded it."""
    from rhesis.backend.app.crud import endpoint as endpoint_crud
    from rhesis.backend.app.database import bind_scope_to_session
    from rhesis.backend.app.services.test_set import get_test_set

    organization_id = str(test_run.organization_id) if test_run.organization_id else ""
    user_id = str(test_run.user_id) if test_run.user_id else None
    # The run's project, for every session the run opens: without it the project GUC set by
    # BaseJob.get_db_session() is wiped and fail-closed RLS hides the run's rows. The endpoint
    # was loaded under it, so its spans are in this project too.
    project_id = str(test_run.project_id) if test_run.project_id else ""
    scope = (organization_id, user_id or "", project_id)
    bind_scope_to_session(session, *scope)

    # Both raise ItemDeletedException for a soft-deleted row, which fails the task at once
    # (BaseTask.dont_autoretry_for) instead of retrying against a row that won't come back.
    if test_set is None:
        test_set = get_test_set(session, str(test_run.test_set_id), organization_id)
    endpoint = endpoint_crud.get_endpoint(
        session, test_run.endpoint_id, organization_id, user_id, project_id=project_id or None
    )
    if not endpoint:
        raise UserFacingValueError(f"Endpoint {test_run.endpoint_id} not found")
    # A run with no project of its own stores its spans in the endpoint's, as spans need one.
    project_id = project_id or str(endpoint.project_id or "")
    _prime_auth(session, endpoint)

    test_data, input_files = _prefetch_tests(session, tests, organization_id)
    per_test_metric_configs, judging = _metric_configs(
        session, test_run, test_set, test_data, scope
    )
    # Only the models this run uses (app/services/run_models.py); after the tests and
    # metrics load, so one edited since dispatch still gets its model.
    run_models = resolve_run_models(
        session,
        test_run,
        live_backends=metric_backends(session, judging.values()),
        live_simulates=any(test.simulate for test in test_data.values()),
    )

    execution_options = resolve_execution_options(
        test_run.run_config or {}, str(test_run.id), effective_endpoint_timeout(endpoint)
    )
    if mode is ExecutionMode.SEQUENTIAL:
        execution_options["batch_concurrency"] = 1

    ctx = ExecutionContext(
        test_run=test_run,
        endpoint=endpoint,
        organization_id=organization_id,
        user_id=user_id,
        project_id=project_id or None,
        execution_model=run_models.execution,
        evaluation_model=run_models.evaluation,
        evaluation_text_model=_resolve_text_model(session, user_id, run_models.evaluation),
        per_test_metric_configs=per_test_metric_configs,
        # Now, while the session is open: a `model_id` left unresolved can't be honoured
        # later, and its metric would quietly fall back to the default judge.
        metric_models=resolve_metric_judge_models(
            session, organization_id, per_test_metric_configs
        ),
        test_data=test_data,
        input_files=input_files,
        existing=finished_plays(session, test_run),
        planned_metrics=planned_metrics_by_test(session, test_run.id, list(test_data)),
        contracts=_stored_contracts(test_data),
        connector_metric_sender=_metric_sender(project_id, endpoint, organization_id),
        unreported_targets=unreported_targets(endpoint),
        evaluation_timeout=resolve_project_evaluation_timeout(session, project_id or None),
        **execution_options,
    )
    for row in (endpoint, test_run, test_set, *test_data.values()):
        session.expunge(row)
    return ctx
