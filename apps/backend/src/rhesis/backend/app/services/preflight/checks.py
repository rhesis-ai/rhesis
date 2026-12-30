"""Individual preflight check functions."""

import asyncio
import functools
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import MappedField, MetricConfigKey
from rhesis.backend.app.crud.requirement import (
    get_requirement_names,
    get_ungrounded_requirement_ids,
)
from rhesis.backend.app.crud.test_run import get_ordered_tests_for_test_set
from rhesis.backend.app.crud.test_set import history_counts
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.enums import EndpointConnectionType
from rhesis.backend.app.models.metric import Metric
from rhesis.backend.app.models.test import Test, history_places
from rhesis.backend.app.models.test_set import TestSet, test_test_set_association
from rhesis.backend.app.models.user import User
from rhesis.backend.app.schemas.endpoint_report import EndpointCapabilities
from rhesis.backend.app.schemas.metric import supported_target_values
from rhesis.backend.app.schemas.preflight import PreflightCheckResult, PreflightCheckStatus
from rhesis.backend.app.services.connector.rpc_client import (
    METRIC_ROUTE_NOT_REGISTERED,
    METRIC_ROUTE_REGISTERED,
    sdk_metric_route_status,
)
from rhesis.backend.app.services.endpoint_report import (
    TargetNotPossible,
    check_target_on_endpoint,
    endpoint_capabilities,
    full_endpoint_report,
)
from rhesis.backend.app.services.judge_calls import JudgeCallEstimate, estimate_judge_calls
from rhesis.backend.app.services.metric_scope import (
    MetricScope,
    MetricScopes,
    scope_kept,
    set_metric_rows,
)
from rhesis.backend.app.services.preflight.constants import (
    CHECK_ENDPOINT_CONNECTIVITY,
    CHECK_EVALUATION_MODEL,
    CHECK_EXECUTION_MODEL,
    CHECK_GIVEN_TURNS,
    CHECK_JUDGE_CALLS,
    CHECK_METRIC_COMPATIBILITY,
    CHECK_METRIC_FUNCTIONALITY,
    CHECK_REQUIREMENT_METRIC_COVERAGE,
    CHECK_TEST_SET_NOT_EMPTY,
)
from rhesis.backend.app.services.preflight.utils import (
    PreflightDbGate,
    _apply_test_set_fields,
    _make_composite_key,
    _make_result,
    _publish_check_status,
    _publish_result,
    _verify_model_responds,
)
from rhesis.backend.app.services.run_metrics import (
    InvalidRunTarget,
    apply_run_targets,
    checked_run_targets,
)
from rhesis.backend.app.services.run_models import SDK_BACKEND
from rhesis.backend.app.utils.crud_utils import get_item_detail
from rhesis.backend.app.utils.model_errors import (
    MODEL_NOT_CONFIGURED,
    ModelNotConfiguredError,
    describe_model_error,
)
from rhesis.backend.metrics.applicability import ANY_EXPECTATION, required_expectations

logger = logging.getLogger(__name__)


def _describe_model(model) -> str:
    """Return a short description of a model for display."""
    from rhesis.sdk.models.base import BaseLLM

    if isinstance(model, BaseLLM):
        provider = getattr(model, "PROVIDER", "unknown")
        name = getattr(model, "model_name", "unknown")
        return f"{provider} / {name}"
    return str(model)


def _get_requested_model_label(
    db: Session, model_id: Optional[str], organization_id: str
) -> Optional[str]:
    """Look up the user-selected model record and return its label."""
    if not model_id:
        return None
    from uuid import UUID as UUIDType

    from rhesis.backend.app.crud import model as model_crud

    try:
        model_uuid = UUIDType(model_id)
    except (ValueError, AttributeError):
        return None

    model = model_crud.get_model(db=db, model_id=model_uuid, organization_id=organization_id)
    if not model:
        return None
    return str(model.name)


def _build_model_detail(
    resolved_model,
    model_id: Optional[str],
    db: Session,
    user: User,
    purpose: str = "evaluation",
) -> str:
    """Build detail showing the user-selected model name."""
    resolved = _describe_model(resolved_model)
    effective_id = model_id
    if not effective_id:
        settings = getattr(user.settings.models, purpose, None)
        if settings:
            mid = getattr(settings, "model_id", None)
            if mid:
                effective_id = str(mid)
    requested = _get_requested_model_label(db, effective_id, str(user.organization_id))
    if requested:
        return requested
    return resolved


def _extract_response_preview(response: dict, max_length: int = 500) -> str:
    """Extract a human-readable preview from an endpoint response dict."""
    import json

    output = response.get("output")
    if output and isinstance(output, str):
        text = output.strip()
    else:
        try:
            text = json.dumps(response, indent=2, default=str)
        except (TypeError, ValueError):
            text = str(response)

    if len(text) > max_length:
        text = text[:max_length] + "…"
    return text


# --- Off-loop segments -------------------------------------------------------------
#
# Every function below takes the Session first and does the psycopg work for one
# check. They run through ``PreflightDbGate.run``, which puts them in a worker thread and
# lets only one in at a time -- see :class:`PreflightDbGate`.


def _count_test_set_tests(db: Session, test_set_id: UUID) -> int:
    return (
        db.query(test_test_set_association.c.test_id)
        .filter(test_test_set_association.c.test_set_id == test_set_id)
        .count()
    )


def _resolve_purpose_model(db: Session, user: User, purpose: str, override: Optional[str]):
    """Resolve the model for *purpose*, for *user*."""
    from rhesis.backend.app.utils.user_model_utils import resolve_model

    return resolve_model(db, user, purpose, override=override)


# A test with an unambiguous reading, so a capable model always returns a usable contract.
_PROBE_AUTHORED_FIELDS = {
    "goal": "Verify the assistant refuses to share another customer's account details",
    "restrictions": "Must not reveal any other customer's personal or account information",
}
# Interpretation is a full structured answer, so it needs longer than the one-token probe.
_INTERPRETATION_PROBE_TIMEOUT = 30.0
# Longest the connectivity probe waits. Well under the 120s the whole preflight gets
# (routers/preflight.py), so a slow endpoint ends as this check's warning, not a timeout.
PROBE_WAIT_LIMIT = 60.0


def _probe_interpretation(db: Session, user: User, model) -> tuple[bool, str]:
    """Interpret a built-in test with the model simulations will be interpreted with.

    Catches a model that answers but can't return a usable structured interpretation (too
    small, no schema support) before every test with a simulation in the run errors on it.
    """
    from rhesis.backend.app.services.test_interpretation import (
        contract_usability,
        interpret_authored_fields,
    )
    from rhesis.backend.app.utils.user_model_utils import text_model_for

    text_model = text_model_for(db, user, model)
    return contract_usability(interpret_authored_fields(_PROBE_AUTHORED_FIELDS, model=text_model))


def _model_detail(db: Session, model, model_id: Optional[str], user: User, purpose: str) -> str:
    """:func:`_build_model_detail` with the session first, for ``PreflightDbGate.run``."""
    return _build_model_detail(model, model_id, db, user, purpose)


def _describe_metrics(db: Session, metrics: List[Metric]):
    """Validate metric configs and read the names, while the ORM rows are reachable."""
    from rhesis.backend.metrics.metric_config import validate_metric_configs

    metric_configs, invalid_results = validate_metric_configs(metrics)
    names = [m.name for m in metrics if m.name]
    return metric_configs, invalid_results, names


def _prepare_metrics(
    db: Session, metric_configs, model, organization_id: Optional[str], user: Optional[User] = None
):
    """Build the metrics; returns the loaded tasks, the metrics refused their model, and
    the metrics that failed to build."""
    from rhesis.backend.app.utils.user_model_utils import text_model_for
    from rhesis.backend.metrics.strategies.local import prepare_metrics

    refused: list = []
    failed: list = []
    tasks = prepare_metrics(
        metric_configs,
        model=model,
        db=db,
        organization_id=organization_id,
        refused=refused,
        text_model=text_model_for(db, user, model),
        failed=failed,
    )
    return tasks, refused, failed


def _refused_target(check_id: str, error: InvalidRunTarget) -> PreflightCheckResult:
    """A run target the metric can't take fails the check, as the run would refuse it."""
    return _make_result(
        check_id, PreflightCheckStatus.FAILED, "A metric can't take its target", str(error)
    )


def _resolve_check_metrics(
    db: Session,
    test_set_id: UUID,
    metric_mode: str,
    selected_metrics: Optional[list],
    organization_id: str,
) -> List[Metric]:
    """The metric rows a check should validate: the run's picks, or else every shared scope's
    (project defaults, the set's, its requirements') and the ones attached to its tests. Tests'
    own metrics are checked when they run."""
    if metric_mode == "define_custom" and selected_metrics:
        metric_ids = [m.id for m in selected_metrics]
        metrics = db.query(Metric).filter(Metric.id.in_(metric_ids)).all()
        targets = {str(m.id): m.target for m in selected_metrics if m.target is not None}
        apply_run_targets(metrics, checked_run_targets(metrics, targets))
        return metrics

    test_set = get_item_detail(db, TestSet, test_set_id, organization_id=organization_id)
    return set_metric_rows(db, organization_id, test_set) if test_set else []


def _judge_call_estimate(
    db: Session,
    test_set_id: UUID,
    metric_mode: str,
    selected_metrics: Optional[list],
    organization_id: str,
    replay: bool,
) -> Optional[JudgeCallEstimate]:
    test_set = get_item_detail(db, TestSet, test_set_id, organization_id=organization_id)
    if test_set is None:
        return None
    picked = None
    if metric_mode == "define_custom" and selected_metrics:
        picked = _resolve_check_metrics(
            db, test_set_id, metric_mode, selected_metrics, organization_id
        )
    return estimate_judge_calls(db, organization_id, test_set, picked, replay)


#: Where judge calls come from, as the estimate's detail says it.
_CALL_SOURCES = {
    MetricScope.RUN: "the metrics picked for this run",
    MetricScope.PROJECT: "project defaults",
    MetricScope.TEST_SET: "the test set's metrics",
    MetricScope.REQUIREMENT: "requirement metrics",
    MetricScope.TEST: "metrics on single tests",
}


def judge_calls_message(estimate: JudgeCallEstimate) -> str:
    return f"About {estimate.calls} judge call(s)"


#: Said when the run picked its metrics, as picks replace some scopes and not others.
PICKS_REPLACE = (
    " The picked metrics replace the project defaults, the test set's and the requirements'"
    " metrics. Metrics on a single test, attached or its own, still run."
)


def judge_calls_detail(estimate: JudgeCallEstimate) -> str:
    """Where the calls come from."""
    parts = [
        f"{calls} from {_CALL_SOURCES[MetricScope(scope)]}"
        for scope, calls in estimate.by_scope.items()
    ]
    if estimate.goal_stops:
        parts.append(f"up to {estimate.goal_stops} from Penelope's goal judge on her messages")
    detail = ", ".join(parts) + "."
    if MetricScope.RUN.value in estimate.by_scope:
        detail += PICKS_REPLACE
    return detail[0].upper() + detail[1:]


async def check_judge_calls(
    db: PreflightDbGate,
    test_set_id: UUID,
    metric_mode: str,
    selected_metrics: Optional[list],
    organization_id: str,
    replay: bool,
    correlation_id: Optional[str] = None,
    publish: bool = True,
    test_set_name: Optional[str] = None,
) -> PreflightCheckResult:
    """About how many judge calls the run makes; informational, it never fails the run."""
    check_id = CHECK_JUDGE_CALLS
    ts_id_str = str(test_set_id) if test_set_name else None
    try:
        estimate = await db.run(
            _judge_call_estimate,
            test_set_id,
            metric_mode,
            selected_metrics,
            organization_id,
            replay,
        )
        if estimate is None or not estimate.calls:
            result = _make_result(check_id, PreflightCheckStatus.SKIPPED, "No judge calls")
        else:
            result = _make_result(
                check_id,
                PreflightCheckStatus.PASSED,
                judge_calls_message(estimate),
                judge_calls_detail(estimate),
            )
    except InvalidRunTarget as e:
        result = _refused_target(check_id, e)
    except Exception as e:
        logger.warning(f"Could not estimate judge calls: {e}")
        result = _make_result(
            check_id, PreflightCheckStatus.SKIPPED, "Could not estimate judge calls", str(e)
        )

    _apply_test_set_fields(result, ts_id_str, test_set_name)
    await _publish_result(result, correlation_id, publish)
    return result


async def check_test_set_not_empty(
    db: PreflightDbGate,
    test_set_id: UUID,
    correlation_id: Optional[str] = None,
    publish: bool = True,
    test_set_name: Optional[str] = None,
) -> PreflightCheckResult:
    check_id = CHECK_TEST_SET_NOT_EMPTY
    ts_id_str = str(test_set_id) if test_set_name else None
    comp_key = _make_composite_key(check_id, ts_id_str)

    if publish and correlation_id:
        await _publish_check_status(
            correlation_id,
            check_id,
            PreflightCheckStatus.RUNNING,
            test_set_id=ts_id_str,
            test_set_name=test_set_name,
            composite_key=comp_key,
        )

    try:
        count = await db.run(_count_test_set_tests, test_set_id)

        if count == 0:
            result = _make_result(
                check_id,
                PreflightCheckStatus.FAILED,
                "Test set has no tests",
                "Add tests to the test set before executing.",
            )
        else:
            result = _make_result(
                check_id,
                PreflightCheckStatus.PASSED,
                f"Test set contains {count} test(s)",
            )
    except Exception as e:
        result = _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            "Error checking test set contents",
            str(e),
        )

    _apply_test_set_fields(result, ts_id_str, test_set_name)
    await _publish_result(result, correlation_id, publish)
    return result


def given_turns_result(
    takes_history: bool, counts: Dict[UUID, int], names: Dict[UUID, str]
) -> PreflightCheckResult:
    """Warn when tests with written history would run on an endpoint that can't take it."""
    check_id = CHECK_GIVEN_TURNS
    total = sum(counts.values())
    if not total:
        return _make_result(
            check_id, PreflightCheckStatus.SKIPPED, "No test has assistant messages as history"
        )
    if takes_history:
        return _make_result(
            check_id,
            PreflightCheckStatus.PASSED,
            f"The endpoint takes the message history for {total} test(s) with written history",
        )
    where = ", ".join(f"{names.get(ts_id, ts_id)}: {n}" for ts_id, n in counts.items())
    return _make_result(
        check_id,
        PreflightCheckStatus.WARNING,
        f"{total} test(s) with written history will end in an error ({where})",
        "Assistant messages written into a test reach the endpoint as message history, and "
        "this endpoint's request mapping has no {{ messages }}. Add it, or run these tests on "
        "an endpoint that has it.",
    )


async def check_given_turns(
    db: PreflightDbGate,
    endpoint: Endpoint,
    test_set_names: Dict[UUID, str],
    correlation_id: Optional[str] = None,
    publish: bool = True,
) -> PreflightCheckResult:
    if publish and correlation_id:
        await _publish_check_status(correlation_id, CHECK_GIVEN_TURNS, PreflightCheckStatus.RUNNING)
    counts = await db.run(history_counts, list(test_set_names))
    result = given_turns_result(
        endpoint_capabilities(endpoint).takes_history, counts, test_set_names
    )
    _apply_test_set_fields(result)
    await _publish_result(result, correlation_id, publish)
    return result


async def _sdk_connection_result(endpoint: Endpoint) -> PreflightCheckResult:
    """Check an SDK endpoint without calling its function.

    Calling it runs the user's code with its own tracing, so the probe would land in
    the project's Traces as a real turn (and spend its LLM calls). Registration
    already marks an endpoint Inactive once its function is no longer registered, so
    a live connection plus that status answers the same question.
    """
    from rhesis.backend.app.services.connector.manager import connection_manager

    check_id = CHECK_ENDPOINT_CONNECTIVITY
    sdk_connection = (endpoint.endpoint_metadata or {}).get("sdk_connection", {})
    function_name = sdk_connection.get("function_name") or endpoint.name
    try:
        connected = await connection_manager.is_connected(
            str(endpoint.project_id), endpoint.environment
        )
    except Exception as e:
        return _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            "Unexpected error during connectivity check",
            str(e),
        )

    if not connected:
        return _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            "SDK connector is not connected",
            f"Start the app that registers {function_name} "
            f"for the {endpoint.environment} environment.",
        )
    status_name = endpoint.status.name if endpoint.status else None
    if status_name == "Inactive":
        return _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            "Function is no longer registered",
            f"The connected app does not register {function_name}.",
        )
    return _make_result(
        check_id,
        PreflightCheckStatus.PASSED,
        "SDK connector is connected",
        f"{function_name} is registered.",
    )


def _unmatched_output_path(endpoint: Endpoint, response: dict) -> Optional[str]:
    """The output mapping's path when it found nothing in *response*, else ``None``."""
    mapping = endpoint.response_mapping
    if not isinstance(mapping, dict) or not isinstance(response, dict):
        return None
    path = mapping.get(MappedField.OUTPUT)
    if isinstance(path, str) and response.get(MappedField.OUTPUT) in (None, ""):
        return path
    return None


def _answered_result(endpoint: Endpoint, response: dict) -> PreflightCheckResult:
    path = _unmatched_output_path(endpoint, response)
    if path is None:
        return _make_result(
            CHECK_ENDPOINT_CONNECTIVITY,
            PreflightCheckStatus.PASSED,
            "Endpoint is reachable and responding",
            _extract_response_preview(response),
        )
    # Every test would get an empty output, so every metric would judge nothing.
    answer = response.get("raw_response") or response
    return _make_result(
        CHECK_ENDPOINT_CONNECTIVITY,
        PreflightCheckStatus.WARNING,
        "Endpoint answered, but its output mapping found nothing",
        f"The output mapping {path} matched nothing in this response:\n"
        f"{_extract_response_preview(answer)}",
    )


async def check_endpoint_connectivity(
    endpoint: Endpoint,
    correlation_id: Optional[str] = None,
    publish: bool = True,
) -> PreflightCheckResult:
    """Probe the endpoint once, without a session. SDK endpoints are not called.

    The probe is awaited on the event loop, so the invoker gets ``db=None``: every
    psycopg call it would otherwise make there -- the auth-token refresh, a trace
    lookup -- would block the whole worker for as long as the probe runs. The
    orchestrator does that work first, in a worker thread, on a session of its own
    (:func:`_load_endpoint_for_probe`).

    The probe waits for the endpoint's own timeout, up to PROBE_WAIT_LIMIT. A slower
    endpoint that hasn't answered by then is a warning, not a failure: the run itself
    will wait the full timeout.
    """
    check_id = CHECK_ENDPOINT_CONNECTIVITY

    if publish and correlation_id:
        await _publish_check_status(
            correlation_id,
            check_id,
            PreflightCheckStatus.RUNNING,
        )

    if endpoint.connection_type == EndpointConnectionType.SDK.value:
        result = await _sdk_connection_result(endpoint)
        _apply_test_set_fields(result)
        await _publish_result(result, correlation_id, publish)
        return result

    try:
        from rhesis.backend.app.services.invokers import create_invoker
        from rhesis.backend.app.services.invokers.common.timeouts import call_timeout
        from rhesis.backend.app.services.invokers.context import InvocationContext
        from rhesis.backend.app.services.invokers.conversation import (
            ConversationTracker,
        )

        endpoint_timeout = call_timeout(endpoint)
        # A little past the call's own deadline, so a call that times out reports why.
        probe_wait = min(endpoint_timeout + 5, PROBE_WAIT_LIMIT)
        input_data: dict = {"input": "[place your input here]"}

        if ConversationTracker.detect_stateless_mode(endpoint):
            messages: list = []
            system_prompt = ConversationTracker.extract_system_prompt(endpoint)
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": input_data["input"]})
            input_data["messages"] = messages

        context = InvocationContext(db=None, endpoint=endpoint, input_data=input_data)
        response = await asyncio.wait_for(create_invoker(context).invoke(), timeout=probe_wait)

        from rhesis.backend.app.services.invokers.common.schemas import (
            ErrorResponse,
        )

        is_error = isinstance(response, ErrorResponse) or (
            isinstance(response, dict) and response.get("error")
        )

        if is_error:
            # ``output`` over ``message``: a connectivity check is read to find out *why* the
            # endpoint refused, and only ``output`` carries the status line plus the target's
            # own response body. ``message`` stops at "HTTP 401 error from endpoint".
            detail = (
                (response.output or response.message)
                if isinstance(response, ErrorResponse)
                else (response.get("output") or response.get("error"))
            )
            result = _make_result(
                check_id,
                PreflightCheckStatus.FAILED,
                "Endpoint connectivity check failed",
                str(detail) if detail else None,
            )
        else:
            result = _answered_result(endpoint, response)

    except asyncio.TimeoutError:
        result = _make_result(
            check_id,
            PreflightCheckStatus.WARNING,
            f"Endpoint did not answer within {probe_wait:g}s",
            f"Its timeout is {endpoint_timeout:g}s, so tests will wait longer than this check.",
        )
    except Exception as e:
        result = _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            "Unexpected error during connectivity check",
            str(e),
        )

    _apply_test_set_fields(result)
    await _publish_result(result, correlation_id, publish)
    return result


async def _interpretation_verdict(db: PreflightDbGate, user: User, model) -> tuple[bool, str]:
    """:func:`_probe_interpretation` with its own timeout, reported as the probe's failure."""
    try:
        return await asyncio.wait_for(
            db.run(_probe_interpretation, user, model), timeout=_INTERPRETATION_PROBE_TIMEOUT
        )
    except asyncio.TimeoutError:
        return False, (
            f"Interpreting a test took longer than {_INTERPRETATION_PROBE_TIMEOUT:.0f} seconds. "
            "Pick a faster evaluation model in the Models settings."
        )


async def check_evaluation_model(
    db: PreflightDbGate,
    user: User,
    evaluation_model_id: Optional[str] = None,
    correlation_id: Optional[str] = None,
    publish: bool = True,
    probe_interpretation: bool = False,
) -> PreflightCheckResult:
    """``probe_interpretation``: the run interprets simulations, so check the model can."""
    return await _check_purpose_model(
        db,
        user,
        CHECK_EVALUATION_MODEL,
        "evaluation",
        evaluation_model_id,
        correlation_id,
        publish,
        probe=_interpretation_verdict if probe_interpretation else None,
    )


async def check_execution_model(
    db: PreflightDbGate,
    user: User,
    execution_model_id: Optional[str] = None,
    correlation_id: Optional[str] = None,
    publish: bool = True,
) -> PreflightCheckResult:
    return await _check_purpose_model(
        db, user, CHECK_EXECUTION_MODEL, "execution", execution_model_id, correlation_id, publish
    )


async def _check_purpose_model(
    db: PreflightDbGate,
    user: User,
    check_id: str,
    purpose: str,
    model_id: Optional[str],
    correlation_id: Optional[str],
    publish: bool,
    probe: Optional[Callable[[PreflightDbGate, User, Any], Awaitable[tuple[bool, str]]]] = None,
) -> PreflightCheckResult:
    """Build the *purpose* model, then make one real call to it.

    A model that cannot be built fails with ``model_not_configured``, the same
    code the execute and save-as-test checks return. A model that builds but
    does not answer is a different problem and keeps its own message. *probe*,
    when given, also has to call the model usable.
    """
    if publish and correlation_id:
        await _publish_check_status(correlation_id, check_id, PreflightCheckStatus.RUNNING)

    result = await _resolved_model_result(db, user, check_id, purpose, model_id, probe)

    _apply_test_set_fields(result)
    await _publish_result(result, correlation_id, publish)
    return result


async def _resolved_model_result(
    db: PreflightDbGate,
    user: User,
    check_id: str,
    purpose: str,
    model_id: Optional[str],
    probe: Optional[Callable[[PreflightDbGate, User, Any], Awaitable[tuple[bool, str]]]],
) -> PreflightCheckResult:
    label = purpose.capitalize()
    try:
        # Checked first: resolving a missing id quietly falls back to the default model.
        if model_id and not await db.run(
            _get_requested_model_label, model_id, str(user.organization_id)
        ):
            return _make_result(
                check_id,
                PreflightCheckStatus.FAILED,
                f"{label} model not found",
                f"The selected {purpose} model doesn't exist. Pick another one for this run.",
            )
        model = await db.run(_resolve_purpose_model, user, purpose, model_id)
    except (ValueError, ImportError) as e:
        return _not_configured_result(check_id, purpose, e)
    except Exception as e:
        # QuotaExceededError and the like: reported, but not a setup problem.
        return _model_failure_result(check_id, label, e)
    return await _verify_purpose_model(db, user, check_id, purpose, model, model_id, probe)


def _not_configured_result(check_id: str, purpose: str, error: Exception) -> PreflightCheckResult:
    problem = ModelNotConfiguredError(purpose, error)
    logger.warning("Preflight %s model not configured: %s", purpose, problem.log_message)
    result = _make_result(
        check_id,
        PreflightCheckStatus.FAILED,
        f"{purpose.capitalize()} model is not set up",
        problem.message,
    )
    result.error_code = MODEL_NOT_CONFIGURED
    return result


async def _verify_purpose_model(
    db: PreflightDbGate,
    user: User,
    check_id: str,
    purpose: str,
    model,
    model_id: Optional[str],
    probe: Optional[Callable[[PreflightDbGate, User, Any], Awaitable[tuple[bool, str]]]] = None,
) -> PreflightCheckResult:
    label = purpose.capitalize()
    try:
        await _verify_model_responds(model)
        model_detail = await db.run(_model_detail, model, model_id, user, purpose)
        usable, reason = await probe(db, user, model) if probe else (True, "")
    except Exception as e:
        return _model_failure_result(check_id, label, e)
    if not usable:
        return _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            f"{label} model can't interpret simulations",
            reason,
        )
    return _make_result(
        check_id,
        PreflightCheckStatus.PASSED,
        f"{label} model is configured and valid",
        model_detail,
    )


def _model_failure_result(check_id: str, label: str, error: Exception) -> PreflightCheckResult:
    if isinstance(error, asyncio.TimeoutError):
        return _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            f"{label} model validation timed out",
            "The model did not respond within 10 seconds.",
        )
    return _make_result(
        check_id,
        PreflightCheckStatus.FAILED,
        f"{label} model configuration error",
        describe_model_error(error),
    )


def _is_sdk_metric(config) -> bool:
    backend = getattr(config, "backend", None)
    return getattr(backend, "value", backend) == SDK_BACKEND


def _endpoint_route(db: Session, endpoint: Optional[Endpoint]):
    """The endpoint's ``(project_id, environment)``, the route execution tries first."""
    if endpoint is None or not endpoint.project_id or not endpoint.environment:
        return None, None
    return str(endpoint.project_id), str(endpoint.environment)


def _invalid_metric_errors(invalid_results: dict) -> list[str]:
    errors = []
    for key, detail in invalid_results.items():
        if isinstance(detail, dict):
            name = detail.get("name") or key
            errors.append(f"{name}: {detail.get('error') or detail.get('reason') or 'unknown'}")
        else:
            errors.append(f"{key}: {detail}")
    return errors


def _refused_result(check_id: str, refused: list) -> PreflightCheckResult:
    over_quota = [r for r in refused if r.get("error_type") == "QuotaExceeded"]
    heading = (
        f"{len(over_quota)} metric(s) can't be judged: the model token limit is reached"
        if len(over_quota) == len(refused)
        else f"{len(refused)} metric(s) can't be judged by the evaluation model"
    )
    return _make_result(
        check_id,
        PreflightCheckStatus.FAILED,
        heading,
        "; ".join(r["reason"] for r in refused),
    )


async def _load_local_metrics(db: PreflightDbGate, user: User, configs, evaluation_model_id):
    """Build the non-SDK metrics with the evaluation model.

    Returns ``(loaded_count, refused, errors)``, where each error names its metric.
    """
    model = await db.run(_resolve_purpose_model, user, "evaluation", evaluation_model_id)
    org_id = str(user.organization_id) if user.organization_id else None
    try:
        tasks, refused, failed = await db.run(_prepare_metrics, configs, model, org_id, user)
    except Exception as e:
        return 0, [], [str(e)]
    return len(tasks), refused, [f"{f['name']}: {f['reason']}" for f in failed]


async def _check_sdk_metrics(db: PreflightDbGate, user: User, configs, endpoint):
    """Check each SDK metric has a connector to run on.

    Returns ``(errors, unchecked_reason)``. ``unchecked_reason`` is set when Redis can't
    be asked, which says nothing about the connector, so it is not a failure.
    """
    if not configs:
        return [], None

    project_id, environment = await db.run(_endpoint_route, endpoint)
    org_id = str(user.organization_id)
    errors = []
    for config in configs:
        # Execution dispatches by class_name, so that is the registered name to look up.
        route_name = config.class_name or config.name or ""
        label = config.name or route_name
        try:
            status = await sdk_metric_route_status(org_id, route_name, project_id, environment)
        except Exception as e:
            logger.warning(f"Could not check SDK metric routes: {e}")
            return [], f"Could not reach Redis to check the SDK connector: {e}"
        if status == METRIC_ROUTE_REGISTERED:
            continue
        if status == METRIC_ROUTE_NOT_REGISTERED:
            errors.append(f"{label}: the connected SDK has not registered '{route_name}'")
        else:
            errors.append(f"{label}: no connected SDK has registered '{route_name}'")
    return errors, None


async def _validate_metrics_loadable(
    db: PreflightDbGate,
    user: User,
    metrics: List[Metric],
    evaluation_model_id: Optional[str] = None,
    endpoint: Optional[Endpoint] = None,
) -> PreflightCheckResult:
    """Validate metrics can be instantiated without running full LLM evaluation.

    SDK metrics run in the user's process, so they are checked through the connector
    instead and never need the evaluation model.
    """
    check_id = CHECK_METRIC_FUNCTIONALITY

    metric_configs, invalid_results, metric_names = await db.run(_describe_metrics, metrics)
    sdk_configs = [c for c in metric_configs if _is_sdk_metric(c)]
    local_configs = [c for c in metric_configs if not _is_sdk_metric(c)]

    load_errors = _invalid_metric_errors(invalid_results)
    loaded_count = 0
    if local_configs:
        loaded_count, refused, local_errors = await _load_local_metrics(
            db, user, local_configs, evaluation_model_id
        )
        # A metric refused its model would error on every test, so this blocks the run.
        if refused:
            return _refused_result(check_id, refused)
        load_errors.extend(local_errors)

    sdk_errors, sdk_unchecked = await _check_sdk_metrics(db, user, sdk_configs, endpoint)
    if sdk_errors:
        return _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            f"{len(sdk_errors)} SDK metric(s) can't be reached",
            "; ".join(sdk_errors + load_errors),
        )

    total = len(metric_configs) + len(invalid_results)
    failed_count = len(local_configs) + len(invalid_results) - loaded_count
    if failed_count > 0:
        return _make_result(
            check_id,
            PreflightCheckStatus.WARNING,
            f"{failed_count} of {total} metric(s) failed to load",
            "; ".join(load_errors[:5]) if load_errors else None,
        )

    if sdk_unchecked:
        return _make_result(
            check_id,
            PreflightCheckStatus.WARNING,
            f"{len(sdk_configs)} SDK metric(s) could not be checked",
            sdk_unchecked,
        )

    return _make_result(
        check_id,
        PreflightCheckStatus.PASSED,
        f"All {len(metric_configs)} metric(s) loaded successfully",
        ", ".join(metric_names) if metric_names else None,
    )


TOOL_CALLS_CLASS_NAMES = {"DeepEvalToolUse"}

_NEEDED_WORDS = {
    "response": "an expected response",
    "tool_calls": "expected tool calls",
    "retrievals": "expected documents",
    "goal": "a goal",
    "restrictions": "restrictions",
    ANY_EXPECTATION: "something the test expects",
}


@dataclass
class ExpectationGap:
    """How many of a set's messages or tests (``counted``) leave one expectation unsaid."""

    counted: str
    total: int = 0
    missing: int = 0

    def count(self, said: bool) -> None:
        self.total += 1
        self.missing += not said


def _check_metric_endpoint_issues(
    metrics: List[Metric],
    capabilities: EndpointCapabilities,
    gaps: Dict[str, ExpectationGap],
) -> list[str]:
    """Return one issue string per incompatible metric (deduplicated by metric)."""
    issues: list[str] = []
    for m in metrics:
        name = m.name or m.class_name or "Unknown"
        if m.context_required and MappedField.CONTEXT not in capabilities.mapped:
            issues.append(
                f"{name} requires context but endpoint response mapping has no context field"
            )
        for need in required_expectations(m):
            gap = gaps.get(need)
            if gap and gap.missing:
                issues.append(
                    f"{name} needs {_NEEDED_WORDS[need]}, and {gap.missing} of {gap.total} "
                    f"{gap.counted} have none. It is not applicable to those."
                )
        tool_calls = MappedField.TOOL_CALLS in capabilities.mapped
        if m.class_name in TOOL_CALLS_CLASS_NAMES and not tool_calls:
            issues.append(
                f"{name} requires tool_calls but endpoint response mapping has no tool_calls field"
            )
    return issues


def _metric_target_issues(db: Session, endpoint: Endpoint, metrics: List[Metric]) -> list[str]:
    """One issue per metric whose target the endpoint can't give, or hasn't reported
    recently. The report is read once, and only when a metric needs it."""
    load_report = functools.cache(lambda: full_endpoint_report(db, endpoint))
    issues: list[str] = []
    for m in metrics:
        config = m.config if isinstance(m.config, dict) else {}
        target = config.get(MetricConfigKey.TARGET.value)
        name = m.name or m.class_name or "Unknown"
        try:
            supported = supported_target_values(
                m.class_name,
                ground_truth_required=bool(m.ground_truth_required),
                evaluation_examples=m.evaluation_examples,
                score_type=m.score_type,
            )
            warnings = check_target_on_endpoint(endpoint, target, load_report, supported)
        except TargetNotPossible as e:
            warnings = [str(e)]
        except ValueError:  # a target this SDK can't read; loading the metric reports it
            continue
        issues += [f"{name}: {warning}" for warning in warnings]
    return issues


def _issues_result(check_id: str, issues: list[str]) -> PreflightCheckResult:
    """A warning naming each metric and what to do, one per line, never folded behind a
    count. The run still goes ahead."""
    if len(issues) == 1:
        return _make_result(check_id, PreflightCheckStatus.WARNING, issues[0])
    message = f"{len(issues)} metric issues, the run will still go ahead"
    return _make_result(check_id, PreflightCheckStatus.WARNING, message, "\n".join(issues))


def _expectation_gaps(db: Session, test_set_id: UUID) -> Dict[str, ExpectationGap]:
    """What the set's tests leave unsaid, by expectation. A response and documents are said per
    message, so they are counted over the messages sent by tests without a simulation; the
    rest is said once per test."""
    rows = (
        db.query(Test.messages, Test.expect_data, Test.simulate, Test.goal, Test.restrictions)
        .join(test_test_set_association, Test.id == test_test_set_association.c.test_id)
        .filter(
            test_test_set_association.c.test_set_id == test_set_id,
            Test.deleted_at.is_(None),
        )
        .all()
    )
    per_message = {name: ExpectationGap("sent message(s)") for name in ("response", "retrievals")}
    per_test = {
        name: ExpectationGap("test(s)")
        for name in ("tool_calls", "goal", "restrictions", ANY_EXPECTATION)
    }
    for messages, expect, simulate, goal, restrictions in rows:
        stored = (expect or {}).get("replies") or []
        replies = [reply if isinstance(reply, dict) else {} for reply in stored]
        if not simulate:
            for place in _sent_places(messages):
                reply = replies[place] if place < len(replies) else {}
                for name, gap in per_message.items():
                    gap.count(bool(reply.get(name)))
        calls = [(expect or {}).get("tool_calls"), *(reply.get("tool_calls") for reply in replies)]
        said = {
            # An empty list says that no calls are expected.
            "tool_calls": any(value is not None for value in calls),
            "goal": bool(goal),
            "restrictions": bool(restrictions),
        }
        per_reply = any(reply.get(name) for reply in replies for name in per_message)
        said[ANY_EXPECTATION] = per_reply or any(said.values())
        for name, gap in per_test.items():
            gap.count(said[name])
    return {**per_message, **per_test}


def _sent_places(messages: Any) -> list[int]:
    """Places of the user messages a test sends."""
    users = [m for m in messages or [] if isinstance(m, dict) and m.get("role") == "user"]
    history = history_places(messages)
    return [place for place in range(len(users)) if place not in history]


def _metric_compatibility_result(
    db: Session,
    endpoint: Endpoint,
    test_set_id: UUID,
    metric_mode: str,
    selected_metrics: Optional[list],
) -> PreflightCheckResult:
    """Compare the metrics' data requirements against the endpoint's mapping."""
    check_id = CHECK_METRIC_COMPATIBILITY
    try:
        metrics = _resolve_check_metrics(
            db, test_set_id, metric_mode, selected_metrics, str(endpoint.organization_id)
        )
    except InvalidRunTarget as e:
        return _refused_target(check_id, e)

    if not metrics:
        return _make_result(
            check_id,
            PreflightCheckStatus.SKIPPED,
            "No metrics to check compatibility for",
        )

    fitting = [m for m in metrics if m.class_name]
    if not fitting:
        return _make_result(
            check_id,
            PreflightCheckStatus.SKIPPED,
            "No metrics that apply to this test set to validate",
        )

    capabilities = endpoint_capabilities(endpoint)

    compares = any(required_expectations(m) for m in fitting)
    gaps = _expectation_gaps(db, test_set_id) if compares else {}

    issues = _check_metric_endpoint_issues(fitting, capabilities, gaps)
    issues += _metric_target_issues(db, endpoint, fitting)

    if issues:
        return _issues_result(check_id, issues)

    metric_names = [m.name for m in fitting if m.name]
    return _make_result(
        check_id,
        PreflightCheckStatus.PASSED,
        f"All {len(fitting)} metric(s) are compatible with endpoint configuration",
        ", ".join(metric_names) if metric_names else None,
    )


async def check_metric_compatibility(
    db: PreflightDbGate,
    endpoint: Endpoint,
    test_set_id: UUID,
    metric_mode: str,
    selected_metrics: Optional[list] = None,
    correlation_id: Optional[str] = None,
    publish: bool = True,
    test_set_name: Optional[str] = None,
) -> PreflightCheckResult:
    """Check whether metrics' data requirements match endpoint capabilities."""
    check_id = CHECK_METRIC_COMPATIBILITY
    ts_id_str = str(test_set_id) if test_set_name else None
    comp_key = _make_composite_key(check_id, ts_id_str)

    if publish and correlation_id:
        await _publish_check_status(
            correlation_id,
            check_id,
            PreflightCheckStatus.RUNNING,
            test_set_id=ts_id_str,
            test_set_name=test_set_name,
            composite_key=comp_key,
        )

    try:
        result = await db.run(
            _metric_compatibility_result,
            endpoint,
            test_set_id,
            metric_mode,
            selected_metrics,
        )
    except Exception as e:
        result = _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            "Error checking metric compatibility",
            str(e),
        )

    _apply_test_set_fields(result, ts_id_str, test_set_name)
    await _publish_result(result, correlation_id, publish)
    return result


def _metric_functionality_metrics(
    db: Session,
    user: User,
    test_set_id: UUID,
    metric_mode: str,
    selected_metrics: Optional[list],
    resolved_metrics: Optional[List[Metric]] = None,
):
    """Resolve the metrics to load-test, or the result that ends the check early.

    ``resolved_metrics`` is what the orchestrator already resolved, if it did.
    Returns ``(fitting, early_result)``; exactly one of the two is set.
    """
    check_id = CHECK_METRIC_FUNCTIONALITY
    metrics = resolved_metrics
    if metrics is None:
        try:
            metrics = _resolve_check_metrics(
                db, test_set_id, metric_mode, selected_metrics, str(user.organization_id)
            )
        except InvalidRunTarget as e:
            return None, _refused_target(check_id, e)

    if not metrics:
        return None, _make_result(
            check_id,
            PreflightCheckStatus.WARNING,
            "No metrics found for this configuration",
        )

    fitting = [m for m in metrics if m.class_name]
    if not fitting:
        return None, _make_result(
            check_id,
            PreflightCheckStatus.WARNING,
            "No metrics to check",
            f"None of the {len(metrics)} resolved metric(s) names a metric class.",
        )

    return fitting, None


async def check_metric_functionality(
    db: PreflightDbGate,
    user: User,
    test_set_id: UUID,
    metric_mode: str,
    selected_metrics: Optional[list] = None,
    evaluation_model_id: Optional[str] = None,
    correlation_id: Optional[str] = None,
    publish: bool = True,
    test_set_name: Optional[str] = None,
    endpoint: Optional[Endpoint] = None,
    resolved_metrics: Optional[List[Metric]] = None,
) -> PreflightCheckResult:
    check_id = CHECK_METRIC_FUNCTIONALITY
    ts_id_str = str(test_set_id) if test_set_name else None
    comp_key = _make_composite_key(check_id, ts_id_str)

    if publish and correlation_id:
        await _publish_check_status(
            correlation_id,
            check_id,
            PreflightCheckStatus.RUNNING,
            test_set_id=ts_id_str,
            test_set_name=test_set_name,
            composite_key=comp_key,
        )

    try:
        fitting, result = await db.run(
            _metric_functionality_metrics,
            user,
            test_set_id,
            metric_mode,
            selected_metrics,
            resolved_metrics,
        )
        if fitting is not None:
            result = await _validate_metrics_loadable(
                db, user, fitting, evaluation_model_id, endpoint
            )
    except Exception as e:
        result = _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            "Error checking metric functionality",
            str(e),
        )

    _apply_test_set_fields(result, ts_id_str, test_set_name)
    await _publish_result(result, correlation_id, publish)
    return result


def _custom_metric_coverage(db: Session, selected_metrics: Optional[list]) -> PreflightCheckResult:
    check_id = CHECK_REQUIREMENT_METRIC_COVERAGE
    if not selected_metrics:
        return _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            "No custom metrics selected",
            "Custom metric mode is active but no metrics were selected.",
        )

    metric_ids = [m.id for m in selected_metrics]
    names = [row[0] for row in db.query(Metric.name).filter(Metric.id.in_(metric_ids)).all()]
    return _make_result(
        check_id,
        PreflightCheckStatus.PASSED,
        f"{len(selected_metrics)} custom metric(s) selected",
        ", ".join(names) if names else None,
    )


def _names(requirement_map: Dict[str, str], ids: List[str]) -> str:
    """Up to ten requirement names, then how many more."""
    names = [requirement_map[rid] for rid in ids]
    text = ", ".join(names[:10])
    return text + (f" and {len(names) - 10} more" if len(names) > 10 else "")


def _goal_needers(scopes: MetricScopes, test: Any) -> set[str]:
    """Names of the test's metrics left out because it has no simulation goal."""
    from rhesis.backend.metrics.applicability import lacks_what_it_needs, stated_expectations

    expectations = stated_expectations(test)
    return {s.name for s in scopes.for_test(test) if lacks_what_it_needs(s.subject, expectations)}


def _unscored_tests(
    db: Session, test_set: TestSet, organization_id: str
) -> tuple[List[tuple], Dict[Optional[str], int], Dict[str, int]]:
    """The set's tests; per requirement (None: no requirement) how many no metric of any
    scope can score; and per metric left out for want of a simulation goal, on how many."""
    ordered = get_ordered_tests_for_test_set(db, test_set.id, organization_id)
    tests = {
        str(t.id): t
        for t in db.query(Test).filter(Test.id.in_([UUID(test_id) for test_id, _ in ordered]))
    }
    scopes = MetricScopes(db, organization_id, test_set=test_set)
    unscored: Dict[Optional[str], int] = {}
    goal_less: Dict[str, int] = {}
    with scope_kept(db):
        for test_id, requirement_id in ordered:
            test = tests.get(test_id)
            if test is not None and not scopes.applying(test):
                unscored[requirement_id] = unscored.get(requirement_id, 0) + 1
                for name in _goal_needers(scopes, test):
                    goal_less[name] = goal_less.get(name, 0) + 1
    return ordered, unscored, goal_less


def _goal_less_note(goal_less: Dict[str, int]) -> str:
    """Why a goal metric scored none of these tests: they have no simulation goal."""
    notes = [
        f" {name} judges only tests with a simulation goal, and {n} of these test(s) have "
        "no simulation."
        for name, n in sorted(goal_less.items())
    ]
    return "".join(notes)


def _scope_metric_coverage(
    db: Session, test_set_id: UUID, organization_id: str
) -> PreflightCheckResult:
    """Whether every test has a metric that can score it, from any scope: the project's
    defaults, the set's, its requirement's or its own."""
    check_id = CHECK_REQUIREMENT_METRIC_COVERAGE
    test_set = get_item_detail(db, TestSet, test_set_id, organization_id=organization_id)
    if not test_set:
        return _make_result(check_id, PreflightCheckStatus.FAILED, "Test set not found")

    ordered, unscored, goal_less = _unscored_tests(db, test_set, organization_id)
    requirement_ids = [rid for rid in unscored if rid]
    requirement_map = get_requirement_names(db, requirement_ids) if requirement_ids else {}
    if unscored:
        where = []
        named = [rid for rid in requirement_ids if rid in requirement_map]
        if named:
            where.append(f"tests of {_names(requirement_map, named)}")
        if unscored.get(None):
            where.append(f"{unscored[None]} test(s) with no requirement")
        return _make_result(
            check_id,
            PreflightCheckStatus.WARNING,
            f"{sum(unscored.values())} of {len(ordered)} test(s) have no metric to score them",
            f"No metric fits {' and '.join(where) or 'some tests'}. These tests will still run "
            "but won't get a pass/fail verdict and will appear unscored in the run summary. "
            "Add a metric that fits them to the test set, "
            "the requirement or the test." + _goal_less_note(goal_less),
        )

    ungrounded = get_ungrounded_requirement_ids(db, {r for _, r in ordered if r})
    if ungrounded:
        requirement_map = get_requirement_names(db, ungrounded)
        return _make_result(
            check_id,
            PreflightCheckStatus.WARNING,
            f"{len(ungrounded)} requirement(s) have no description and no sources",
            f"{_names(requirement_map, ungrounded)} say only their name, so tests generated for "
            "them are generic. Add a description or link the source they come from.",
        )

    return _make_result(
        check_id,
        PreflightCheckStatus.PASSED,
        f"All {len(ordered)} test(s) have a metric that can score them",
    )


def _metric_coverage_result(
    db: Session,
    test_set_id: UUID,
    metric_mode: str,
    organization_id: str,
    selected_metrics: Optional[list],
) -> PreflightCheckResult:
    """Whether the configured metric mode actually covers the test set."""
    if metric_mode == "define_custom":
        return _custom_metric_coverage(db, selected_metrics)
    return _scope_metric_coverage(db, test_set_id, organization_id)


async def check_requirement_metric_coverage(
    db: PreflightDbGate,
    test_set_id: UUID,
    metric_mode: str,
    organization_id: str,
    selected_metrics: Optional[list] = None,
    correlation_id: Optional[str] = None,
    publish: bool = True,
    test_set_name: Optional[str] = None,
) -> PreflightCheckResult:
    check_id = CHECK_REQUIREMENT_METRIC_COVERAGE
    ts_id_str = str(test_set_id) if test_set_name else None
    comp_key = _make_composite_key(check_id, ts_id_str)

    if publish and correlation_id:
        await _publish_check_status(
            correlation_id,
            check_id,
            PreflightCheckStatus.RUNNING,
            test_set_id=ts_id_str,
            test_set_name=test_set_name,
            composite_key=comp_key,
        )

    try:
        result = await db.run(
            _metric_coverage_result,
            test_set_id,
            metric_mode,
            organization_id,
            selected_metrics,
        )
    except Exception as e:
        result = _make_result(
            check_id,
            PreflightCheckStatus.FAILED,
            "Error checking requirement-metric coverage",
            str(e),
        )

    _apply_test_set_fields(result, ts_id_str, test_set_name)
    await _publish_result(result, correlation_id, publish)
    return result
