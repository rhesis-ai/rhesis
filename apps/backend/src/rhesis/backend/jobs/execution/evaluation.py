"""The traces metrics judge, and what a test expects of them.

Built from an endpoint's response or a conversation, live or stored.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

from rhesis.backend.app.constants import GOAL_ACHIEVEMENT_CLASS, MetricType
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.utils.response_extractor import extract_response_with_fallback
from rhesis.backend.jobs.execution.constants import (
    CONVERSATION_SUMMARY_KEY,
    PENELOPE_EVALUATED_METRICS,
    PENELOPE_GOAL_METRIC_KEY,
    PENELOPE_MESSAGE_KEY,
    TARGET_RESPONSE_KEY,
    TURN_CONTEXT_KEY,
    TURN_METADATA_KEY,
    TURN_TOOL_CALLS_KEY,
)
from rhesis.backend.metrics.applicability import (
    expected_tool_calls,
    expected_tool_calls_per_turn,
)
from rhesis.backend.metrics.inputs import ResponseTrace, TraceLoader
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.expectations import Expectations

if TYPE_CHECKING:
    from rhesis.sdk.metrics import MetricConfig
    from rhesis.sdk.metrics.conversational.types import ConversationHistory

logger = logging.getLogger(__name__)


def _record_discard_reason(stored_output: Dict[str, Any], reason: str) -> None:
    """Attach a user-facing reason to the trace being re-scored, for a discard the UI must
    explain rather than just leave as an unexplained Error status.

    ``stored_output`` is the dict that gets saved as the new ``test_output``, so writing to it
    is how the reason reaches storage.

    Uses the same ``error`` key as a live test whose contract is unusable before the
    conversation even runs (``batch/invocation._not_run``): one field, one meaning. It doesn't
    trip ``response_extractor``'s HTTP-error detection, which also needs
    ``status_code >= 400``.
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
    output kept its trace id) is the trace built from the summary, and then it has no timing.
    """
    from rhesis.backend.app.services.telemetry.evaluation_trace import (
        evaluation_trace_loader,
        with_conversation_summary,
    )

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
    return Trace.from_conversation(history) if history is not None else None


def conversation_expectations(
    test_config: Dict[str, Any],
    instructions: Optional[str] = None,
    contract: Optional[Dict[str, Any]] = None,
) -> Expectations:
    """What a multi-turn test expects: its goal, restrictions and tool calls, and the
    instructions and contract the goal judge reads."""
    return Expectations(
        goal=test_config.get("goal") or None,
        instructions=instructions,
        restrictions=test_config.get("restrictions") or None,
        contract=contract,
        tool_calls=expected_tool_calls(test_config),
        tool_calls_per_turn=expected_tool_calls_per_turn(test_config),
    )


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
    from rhesis.backend.app.schemas.evaluation_contract import read_contract
    from rhesis.backend.app.services.test_interpretation import contract_usability

    test_config = test.test_configuration or {}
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
    stored_contract = read_contract(getattr(test, "test_metadata", None))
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


def default_goal_metric_config() -> MetricConfig:
    """The judge Penelope builds for itself on a live run, keyed the way it stores it."""
    from rhesis.sdk.metrics import MetricConfig
    from rhesis.sdk.metrics.providers.native.goal_achievement_judge import (
        DEFAULT_GOAL_ACHIEVEMENT_THRESHOLD,
    )

    return MetricConfig(
        class_name=GOAL_ACHIEVEMENT_CLASS,
        backend="rhesis",
        name=PENELOPE_GOAL_METRIC_KEY,
        score_type="numeric",
        metric_type=MetricType.JUDGE,
        threshold=DEFAULT_GOAL_ACHIEVEMENT_THRESHOLD,
    )


def with_default_goal_metric(metric_configs: List[Any]) -> List[Any]:
    """Score the goal the way a live run does when Penelope is not running.

    A live run ignores any Goal Achievement metric a requirement lists and uses
    Penelope's own judge, so a re-score of the same conversation does the same.
    """
    return [
        mc
        for mc in metric_configs
        if getattr(mc, "class_name", None) not in PENELOPE_EVALUATED_METRICS
    ] + [default_goal_metric_config()]
