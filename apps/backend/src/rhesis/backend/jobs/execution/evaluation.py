"""The one evaluation step: a test's or a production trace's metrics, judged on its trace.

Test runs (batch, sequential and in place) call ``a_evaluate_test``, which reads the test's
trace once and holds it to the test's expectations by place. Production scoring calls
``evaluate_trace`` with no test.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple, Union

from rhesis.backend.app.constants import MIN_TURN_STAMP_SDK_VERSION
from rhesis.backend.app.models.test import Test, runs_as_conversation
from rhesis.backend.app.services.telemetry.evaluation_trace import (
    evaluation_trace_loader,
    with_conversation_summary,
)
from rhesis.backend.app.utils.garak_nul_escape import decode_notes
from rhesis.backend.app.utils.response_extractor import (
    extract_response_with_fallback,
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
from rhesis.backend.jobs.execution.conversation import first_turn
from rhesis.backend.metrics.applicability import stated_expectations, without_turn_stamps
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace, TraceLoader
from rhesis.sdk.entities.trace import TURN_INDEX_ATTRIBUTE, Trace
from rhesis.sdk.metrics.expectations import Expectations

if TYPE_CHECKING:
    from rhesis.backend.jobs.execution.executors.output_providers import ContractResolution
    from rhesis.sdk.metrics.conversational.types import ConversationHistory

logger = logging.getLogger(__name__)


def _record_discard_reason(stored_output: Dict[str, Any], reason: str) -> None:
    """Attach a user-facing reason to the trace being re-scored, for a discard the UI must
    explain rather than just leave as an unexplained Error status.

    ``stored_output`` is the same dict object that becomes the persisted ``test_output`` --
    ``TestRunner.run()`` passes it straight through to ``create_test_result_record`` --
    so mutating it here is how the reason reaches storage without widening this function's
    return type to a tuple, which every caller (including tests) would then need to unpack.

    Uses the same ``error`` key as the live path's synthetic response when a contract is
    unusable before the conversation even runs (``output_providers.resolve_contract``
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
    """The trace of a multi-turn test's conversation, or None when it has no turns.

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
    # Re-scoring reuses whatever contract is currently stored -- it must not re-interpret here,
    # or two back-to-back re-scores with no intervening change could disagree for no reason.
    # Like `goal`/`instructions` in the caller, this reads the test's CURRENT definition rather
    # than a snapshot from when the trace was produced: a trace's own point-in-time
    # understanding isn't preserved anywhere today, and re-score has always meant "score this
    # trace against the test as it reads today" for those two fields, so the contract follows
    # the same rule rather than becoming the one field that freezes at execution time.
    #
    # That said, the stored contract can itself be BEHIND the test's current wording: unlike
    # `goal`/`instructions`, which are read live and can never be stale, the contract is a
    # cached derivative that only gets refreshed by a live run's `ensure_contract` call. An
    # edit with no live run afterward leaves the old contract sitting on the test, describing
    # wording that no longer exists. Scoring against it would silently apply criteria the
    # author no longer wrote. `is_current_for` is the same freshness check `ensure_contract`
    # uses before deciding whether to re-interpret; re-score can't re-interpret (see above), so
    # a stale contract here can only mean Error, never a fallback to legacy scoring -- that
    # fallback is the exact bug this whole mechanism exists to prevent.
    #
    # Absent entirely (test predates evaluation contracts, or has never executed live) falls
    # through to legacy goal-based scoring, unchanged from before contracts existed.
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
    if not sdk_version:
        # Recorded before turns were stamped, such as an older run being re-scored.
        return "Not judged: this trace has no turn stamps. Run the test again to record them."
    return (
        f"Not judged: this trace has no turn stamps. The endpoint runs rhesis-sdk "
        f"{sdk_version}; turn metrics need {MIN_TURN_STAMP_SDK_VERSION} or later."
    )


def _judgeable(
    metrics: List[Any],
    trace: Union[Trace, ResponseTrace],
    expectations: Optional[Expectations],
    in_run: bool,
    sdk_version: Optional[str],
) -> Tuple[List[Any], Dict[str, Any]]:
    """The metrics to judge, and not-judged results for those a test run's conversation
    can't place its turns for. One response is one turn, so it is never checked."""
    if (
        not (in_run and isinstance(trace, Trace))
        or trace.turns_stamped
        or not trace.is_conversation
    ):
        return metrics, {}
    return without_turn_stamps(metrics, expectations, unstamped_reason(sdk_version))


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
    metrics, not_judged = _judgeable(metrics, trace, expectations, in_run, sdk_version)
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
) -> Dict[str, Any]:
    """Async ``evaluate_trace``."""
    metrics, not_judged = _judgeable(metrics, trace, expectations, in_run, sdk_version)
    results = await evaluator.a_evaluate(metrics, trace, expectations) if metrics else {}
    return {**not_judged, **results}


def test_trace(
    test: Test,
    output: Dict[str, Any],
    organization_id: Optional[str],
    project_id: Optional[str],
    user_id: Optional[str],
    unsaved_spans: Sequence[Any] = (),
) -> Optional[Union[Trace, ResponseTrace]]:
    """The trace a test's metrics read, or None when a conversation has no turns. One
    response's stored spans are read only if a metric asks for the trace; a conversation's
    are read here, with each turn's full texts from its summary."""
    if runs_as_conversation(test):
        return conversation_trace(output, organization_id, project_id, user_id, unsaved_spans)
    prompt, _ = first_turn(test)
    return response_trace(
        prompt,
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
