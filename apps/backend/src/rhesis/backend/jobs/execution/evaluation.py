"""The one evaluation step: a test's or a production trace's metrics, judged on its trace.

Test runs (the engine, in-place runs and re-scores) call ``judge_test``, which reads the
test's trace once and holds it to the test's expectations by place. Production scoring calls
``evaluate_trace`` with no test.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from rhesis.backend.app.constants import MIN_TURN_STAMP_SDK_VERSION
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.services.telemetry.evaluation_trace import (
    evaluation_trace_loader,
    with_conversation_summary,
)
from rhesis.backend.app.utils.garak_nul_escape import decode_notes, decode_prompt
from rhesis.backend.app.utils.response_extractor import (
    extract_response_with_fallback,
    get_http_error_status_code,
    has_endpoint_failure_in_result,
    is_unfinished_conversation,
    normalize_context_to_list,
)
from rhesis.backend.jobs.execution.constants import (
    CONVERSATION_SUMMARY_KEY,
    PENELOPE_MESSAGE_KEY,
    TARGET_RESPONSE_KEY,
    TURN_CONTEXT_KEY,
    TURN_METADATA_KEY,
    TURN_TOOL_CALLS_KEY,
)
from rhesis.backend.metrics.applicability import stated_expectations, without_turn_stamps
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace, TraceLoader
from rhesis.sdk.entities.trace import TURN_INDEX_ATTRIBUTE, Trace
from rhesis.sdk.metrics.expectations import Expectations

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from rhesis.backend.jobs.execution.conversation import ContractResolution
    from rhesis.sdk.metrics.conversational.types import ConversationHistory

logger = logging.getLogger(__name__)


def _record_discard_reason(stored_output: Dict[str, Any], reason: str) -> None:
    """Attach a user-facing reason to the trace being re-scored, for a discard the UI must
    explain rather than just leave as an unexplained Error status.

    ``stored_output`` is the same dict object that becomes the persisted ``test_output``, so
    mutating it here is how the reason reaches storage without widening this function's
    return type to a tuple, which every caller (including tests) would then need to unpack.

    Uses the same ``error`` key as the live path's synthetic response when a contract is
    unusable before the conversation even runs (``conversation.resolve_contract``
    callers): one field, one meaning, wherever a multi-turn result ends up Error because of the
    evaluation contract. Safe alongside ``response_extractor``'s HTTP-error detection, which
    additionally requires ``status_code >= 400`` -- an ``error`` string alone doesn't trip it.
    """
    stored_output["error"] = reason


def _build_conversation_history(
    conversation_summary: List[Dict[str, Any]],
) -> Optional[ConversationHistory]:
    """
    Build a ConversationHistory from a Penelope conversation_summary list.

    Each entry in conversation_summary maps to one user+assistant exchange:
    - ``penelope_message``  → user role
    - ``target_response``   → assistant role
    - ``context``           → per-turn retrieval context (optional)
    - ``metadata``          → per-turn structured metadata (optional)
    - ``tool_calls``        → per-turn tool calls by the endpoint (optional)
    """
    messages: List[Dict[str, Any]] = []
    for turn in conversation_summary:
        penelope_msg = turn.get(PENELOPE_MESSAGE_KEY, "")
        target_resp = turn.get(TARGET_RESPONSE_KEY, "")
        assistant_context = turn.get(TURN_CONTEXT_KEY)
        assistant_metadata = turn.get(TURN_METADATA_KEY)
        assistant_tool_calls = turn.get(TURN_TOOL_CALLS_KEY)
        if penelope_msg:
            messages.append({"role": "user", "content": penelope_msg})
        if target_resp:
            asst_msg: Dict[str, Any] = {"role": "assistant", "content": target_resp}
            if assistant_context is not None:
                asst_msg["context"] = assistant_context
            if assistant_metadata is not None:
                asst_msg["metadata"] = assistant_metadata
            if assistant_tool_calls is not None:
                asst_msg["tool_calls"] = assistant_tool_calls
            messages.append(asst_msg)
    if not messages:
        return None
    from rhesis.sdk.metrics.conversational.types import ConversationHistory

    return ConversationHistory.from_messages(messages)


def conversation_trace(
    stored_output: Dict[str, Any],
    organization_id: Optional[str] = None,
    project_id: Optional[str] = None,
    user_id: Optional[str] = None,
    unsaved_spans: Sequence[Any] = (),
) -> Optional[Trace]:
    """The trace of a test's conversation, or None when it has no turns.

    The spans the endpoint left, read once, with each turn's full input and output from the
    conversation summary. Only when there are none (tracing off, a result stored before the
    output kept its trace id) is the trace built from the summary, and then it has no timing;
    its turns are stamped in the summary's order.
    """
    summary = stored_output.get(CONVERSATION_SUMMARY_KEY) or []
    loader = evaluation_trace_loader(
        stored_output, organization_id, project_id, user_id, unsaved_spans
    )
    stored = None
    if loader is not None:
        try:
            stored = loader()
        except Exception:
            logger.warning("Could not read the conversation's trace", exc_info=True)
    if stored is not None and stored.root_spans:
        return with_conversation_summary(stored, summary)

    history = _build_conversation_history(summary)
    if history is None:
        return None
    built = Trace.from_conversation(history)
    for place, root in enumerate(built.root_spans):
        root.attributes[TURN_INDEX_ATTRIBUTE] = place
    return built


def response_trace(
    prompt_content: str,
    result: Any,
    context: List[str],
    trace_loader: Optional[TraceLoader] = None,
) -> ResponseTrace:
    """The trace of one endpoint response, from its mapped output, tool calls and metadata."""
    mapped = result if isinstance(result, dict) else {}
    return ResponseTrace(
        input=prompt_content,
        output=extract_response_with_fallback(result),
        context=context,
        tool_calls=mapped.get("tool_calls"),
        metadata=mapped.get("metadata"),
        loader=trace_loader,
    )


def stored_contract_for_rescore(
    test: Test, stored_output: Dict[str, Any]
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """The test's stored evaluation contract for scoring a stored conversation.

    ``(False, None)`` when it is stale or unusable -- the reason is recorded on
    ``stored_output`` and nothing should be scored. ``(True, None)`` when the test
    has no contract, which falls back to legacy goal-based scoring.
    """
    from rhesis.backend.app.schemas.evaluation_contract import authored_fields, read_contract
    from rhesis.backend.app.services.test_interpretation import contract_usability

    test_config = authored_fields(test) or {}
    # Never re-interpreted here, so a stale contract is an Error, not a fallback to the goal.
    stored_contract = read_contract(getattr(test, "expect_data", None))
    contract_dict: Optional[Dict[str, Any]] = None
    if stored_contract.interpreted_from:
        if not stored_contract.is_current_for(test_config):
            reason = (
                "This test's evaluation contract is out of date -- it no longer matches the "
                "test's current wording. Run the test live, or refresh interpretation, before "
                "re-scoring."
            )
            logger.warning(
                "Test %s's stored evaluation contract is stale for its current wording; "
                "discarding all multi-turn metrics rather than scoring against criteria the "
                "test no longer states.",
                test.id,
            )
            _record_discard_reason(stored_output, reason)
            return False, None
        usable, reason = contract_usability(stored_contract)
        if not usable:
            logger.warning(
                "Test %s has no usable evaluation contract; discarding all multi-turn "
                "metrics rather than reporting an untrustworthy verdict: %s",
                test.id,
                reason,
            )
            _record_discard_reason(stored_output, reason)
            return False, None
        contract_dict = stored_contract.model_dump(mode="json", exclude_none=True)
    return True, contract_dict


def endpoint_sdk_version(endpoint: Any) -> Optional[str]:
    """The rhesis-sdk version an SDK endpoint's app last connected with, if known."""
    metadata = getattr(endpoint, "endpoint_metadata", None) or {}
    return (metadata.get("sdk_connection") or {}).get("sdk_version")


def unstamped_reason(sdk_version: Optional[str]) -> str:
    """Why a turn metric isn't judged on a test run's trace with no turn stamps."""
    # Only a connector app writes its own turns; released SDKs without stamps report no version.
    runs = f"rhesis-sdk {sdk_version}" if sdk_version else "an older rhesis-sdk"
    return (
        f"Not judged: this trace has no turn stamps. The endpoint runs {runs}; "
        f"turn metrics need {MIN_TURN_STAMP_SDK_VERSION} or later."
    )


#: Why a re-score leaves a turn metric not judged on a trace with no turn stamps.
RESCORED_UNSTAMPED_REASON = (
    "Not judged: this trace was recorded before turns were stamped. Update the app to "
    f"rhesis-sdk {MIN_TURN_STAMP_SDK_VERSION} if it is older, then run the test again."
)


def _judgeable(
    metrics: List[Any],
    trace: Union[Trace, ResponseTrace],
    expectations: Optional[Expectations],
    in_run: bool,
    reason: str,
) -> Tuple[List[Any], Dict[str, Any]]:
    """The metrics to judge, and not-judged results for those a test run's conversation
    can't place its turns for. One response is one turn, so it is never checked."""
    if (
        not (in_run and isinstance(trace, Trace))
        or trace.turns_stamped
        or not trace.is_conversation
    ):
        return metrics, {}
    return without_turn_stamps(metrics, expectations, reason)


def evaluate_trace(
    evaluator: MetricEvaluator,
    metrics: List[Any],
    trace: Union[Trace, ResponseTrace],
    expectations: Optional[Expectations] = None,
    *,
    in_run: bool = False,
    sdk_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Judge ``metrics`` on ``trace`` against ``expectations`` (None for production).
    ``in_run`` marks a test run's trace, whose conversation must stamp its turns."""
    reason = unstamped_reason(sdk_version)
    metrics, not_judged = _judgeable(metrics, trace, expectations, in_run, reason)
    # Every metric not judged leaves nothing to evaluate.
    results = evaluator.evaluate(metrics, trace, expectations) if metrics else {}
    return {**not_judged, **results}


async def a_evaluate_trace(
    evaluator: MetricEvaluator,
    metrics: List[Any],
    trace: Union[Trace, ResponseTrace],
    expectations: Optional[Expectations] = None,
    *,
    in_run: bool = False,
    sdk_version: Optional[str] = None,
    rescore: bool = False,
) -> Dict[str, Any]:
    """Async ``evaluate_trace``. A ``rescore`` judges a trace recorded earlier, so its
    reason for a turn left unjudged says so instead of naming an SDK."""
    reason = RESCORED_UNSTAMPED_REASON if rescore else unstamped_reason(sdk_version)
    metrics, not_judged = _judgeable(metrics, trace, expectations, in_run, reason)
    results = await evaluator.a_evaluate(metrics, trace, expectations) if metrics else {}
    return {**not_judged, **results}


def _sent_input(test: Test) -> str:
    """The input of the last turn sent: the one a lone reply answers."""
    sent = [turn for turn in test.turns or [] if turn.get("reply") is None]
    return decode_prompt((sent[-1] if sent else {}).get("input") or "", test.test_metadata)


def test_trace(
    test: Test,
    output: Dict[str, Any],
    organization_id: Optional[str],
    project_id: Optional[str],
    user_id: Optional[str],
    unsaved_spans: Sequence[Any] = (),
) -> Optional[Union[Trace, ResponseTrace]]:
    """The trace a test's metrics read, or None when no turn ran. A conversation's spans are
    read here, with each turn's full texts from its summary. A lone reply is a conversation of
    one turn, whose stored spans are read only if a metric asks for the trace."""
    if CONVERSATION_SUMMARY_KEY in output:
        return conversation_trace(output, organization_id, project_id, user_id, unsaved_spans)
    return response_trace(
        _sent_input(test),
        output,
        normalize_context_to_list(output.get("context")),
        evaluation_trace_loader(output, organization_id, project_id, user_id, unsaved_spans),
    )


async def a_evaluate_test(
    evaluator: MetricEvaluator,
    metrics: List[Any],
    test: Test,
    output: Dict[str, Any],
    *,
    organization_id: Optional[str],
    project_id: Optional[str],
    user_id: Optional[str],
    in_run: bool,
    sdk_version: Optional[str] = None,
    unsaved_spans: Sequence[Any] = (),
    resolved: Optional[ContractResolution] = None,
    rescore: bool = False,
) -> Dict[str, Any]:
    """Judge a test's output on its trace, held to the test's expectations by place.

    ``resolved`` is the contract the run resolved, if any; otherwise a simulated test's
    stored one is read, and a stale or unusable one leaves the test unscored. A scripted test
    has none. ``unsaved_spans`` are spans the run
    hasn't written yet, which the trace includes until it has.
    """
    metrics = _with_probe_notes(metrics, decode_notes(test.test_metadata))
    if not metrics:
        return {}
    contract = None
    if resolved is not None:
        contract = resolved.contract
    elif test.simulate:
        # Only a simulation resolves a contract, so only its stored one can be current.
        usable, contract = stored_contract_for_rescore(test, output)
        if not usable:
            return {}
    # The read blocks, so it runs off the event loop.
    trace = await asyncio.to_thread(
        test_trace, test, output, organization_id, project_id, user_id, unsaved_spans
    )
    if trace is None:
        return {}
    return await a_evaluate_trace(
        evaluator,
        metrics,
        trace,
        stated_expectations(test, contract),
        in_run=in_run,
        sdk_version=sdk_version,
        rescore=rescore,
    )


def _with_probe_notes(metrics: List[Any], probe_notes: Optional[Dict[str, Any]]) -> List[Any]:
    """``metrics`` with a Garak probe's notes (its trigger strings) in the parameters of each
    detector that needs them, unless one already carries its own."""
    if not probe_notes:
        return metrics

    from rhesis.sdk.metrics.providers.garak.registry import is_context_required

    noted = []
    for config in metrics:
        evaluation_prompt = getattr(config, "evaluation_prompt", None)
        parameters = config.parameters or {}
        if (
            evaluation_prompt
            and is_context_required(evaluation_prompt)
            and "probe_notes" not in parameters
        ):
            config = dataclasses.replace(
                config, parameters={**parameters, "probe_notes": probe_notes}
            )
        noted.append(config)
    return noted


def unscoreable(test_id: str, output: Dict[str, Any], scoreable: bool = True) -> bool:
    """Whether a test's output must be stored without metrics: the result is then an Error.

    Checked before judging, which would otherwise score an error output or a partial
    transcript. ``scoreable`` is what the run knows; a stored output says it by carrying an
    error with ``status: error``, as every error row the engine or a re-score writes does.
    """
    if has_endpoint_failure_in_result(output):
        status_code = get_http_error_status_code(output)
        logger.info(f"Endpoint failure for test {test_id} (status_code={status_code})")
        return True
    if is_unfinished_conversation(output):
        logger.info("Test %s reported as Error: Penelope stopped the conversation early", test_id)
        return True
    if not scoreable or (output.get("status") == "error" and output.get("error")):
        logger.info("Test %s reported as Error: %s", test_id, output.get("error"))
        return True
    return False


async def judge_test(
    evaluator: Optional[MetricEvaluator],
    metrics: List[Any],
    test: Test,
    output: Dict[str, Any],
    *,
    scoreable: bool = True,
    on_error: Optional[Callable[[Exception], None]] = None,
    **evaluate: Any,
) -> Dict[str, Any]:
    """The judge step of a run's play, an in-place run and a re-score: no metrics for an
    output that can't be scored, and none when judging fails, after telling ``on_error``.
    ``evaluate`` is what ``a_evaluate_test`` takes."""
    if unscoreable(str(test.id), output, scoreable) or evaluator is None or not metrics:
        return {}
    try:
        return await a_evaluate_test(evaluator, metrics, test, output, **evaluate)
    except Exception as e:
        logger.error(f"Metric evaluation failed for test {test.id}: {e}", exc_info=True)
        if on_error is not None:
            on_error(e)
        return {}


def connector_metric_sender(
    project_id: Optional[str],
    environment: Optional[str],
    organization_id: Optional[str] = None,
):
    """An async callable that sends connector metrics over WebSocket RPC.

    Project-scoped (``ws:routing:{project_id}:{environment}``) when both are known, falling
    back to the org-scoped route (``ws:metric:{organization_id}:{metric_name}``, which every
    connector registering a ``@metric`` writes) on ``sdk_disconnected``. None when neither
    route is known, so the evaluator skips connector metrics.
    """
    if not (project_id and environment) and not organization_id:
        return None

    async def _send(metric_run_id, metric_name, inputs):
        from rhesis.backend.app.services.connector.rpc_client import get_rpc_client

        rpc = await get_rpc_client()

        if project_id and environment:
            result = await rpc.send_and_await_metric_result(
                project_id=project_id,
                environment=environment,
                metric_run_id=metric_run_id,
                metric_name=metric_name,
                inputs=inputs,
                timeout=30.0,
            )
            if result.get("error") != "sdk_disconnected" or not organization_id:
                return result
            logger.info(
                f"No project route for {project_id}:{environment}; "
                f"falling back to org-scoped dispatch for metric '{metric_name}'"
            )

        assert organization_id is not None
        return await rpc.send_and_await_metric_by_org(
            organization_id=organization_id,
            metric_run_id=metric_run_id,
            metric_name=metric_name,
            inputs=inputs,
            timeout=30.0,
        )

    return _send


def evaluator_for(
    db: Session,
    endpoint: Optional[Any],
    organization_id: str,
    user_id: Optional[str],
    evaluation_model: Any,
) -> MetricEvaluator:
    """The evaluator a test's metrics run in when a session is at hand: the run's judge, and
    the tested endpoint's connector for SDK metrics."""
    from rhesis.backend.app.services.endpoint_report import unreported_targets_of
    from rhesis.backend.app.utils.user_model_utils import text_model_for

    project_id = str(endpoint.project_id) if endpoint and endpoint.project_id else None
    return MetricEvaluator(
        model=evaluation_model,
        text_model=text_model_for(db, user_id, evaluation_model),
        db=db,
        organization_id=organization_id,
        connector_metric_sender=connector_metric_sender(
            project_id, endpoint.environment if endpoint else None, organization_id
        ),
        require_model=True,
        unreported_targets=unreported_targets_of(db, endpoint.id, organization_id)
        if endpoint
        else {},
    )
