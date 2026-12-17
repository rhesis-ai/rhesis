"""One test's run: its written turns, sent or given, then Penelope when it simulates.

Penelope and the SDK are imported where they're used: Celery's main process imports this
module at autodiscovery, and that import chain isn't fork-safe.
"""

import logging
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import (
    TYPE_CHECKING,
    Any,
    Awaitable,
    Callable,
    Dict,
    List,
    NamedTuple,
    Optional,
    Tuple,
)

from rhesis.backend.app.utils.garak_nul_escape import decode_prompt
from rhesis.backend.app.utils.response_extractor import (
    extract_response_with_fallback,
    is_endpoint_failure,
)
from rhesis.backend.jobs.execution.constants import (
    CONVERSATION_SUMMARY_KEY,
    NO_EXECUTION_MODEL_ERROR,
    PENELOPE_MESSAGE_KEY,
    TARGET_RESPONSE_KEY,
    TURN_CONTEXT_KEY,
    TURN_METADATA_KEY,
    TURN_TOOL_CALLS_KEY,
)

if TYPE_CHECKING:
    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

logger = logging.getLogger(__name__)

GIVEN_TURNS_NEED_HISTORY = (
    "The test was not run because it has given turns, and this endpoint keeps its own "
    "session: its request mapping has no {{ messages }}, so the history can't reach it."
)

# The stop reason of a conversation whose script ran out with no simulation after it.
SCRIPT_ENDED = "script_ended"


class ContractResolution(NamedTuple):
    contract: Optional[Dict[str, Any]]
    usable: bool
    # Why the contract can't be used, worded for the user; empty when it can.
    reason: str = ""


def unusable_contract_error(reason: str) -> str:
    """The error a test that can't be scored reports instead of running."""
    return f"The test was not run because it could not be scored. {reason}".strip()


def _resolution(test: Any, contract: Any) -> ContractResolution:
    from rhesis.backend.app.services.test_interpretation import contract_usability

    usable, reason = contract_usability(contract)
    if not usable:
        logger.warning("Test %s has no usable evaluation contract: %s", test.id, reason)
        return ContractResolution(None, False, reason)
    return ContractResolution(contract.model_dump(mode="json", exclude_none=True), True)


def stored_resolution(test: Any) -> Optional[ContractResolution]:
    """The contract a test runs with when nothing needs interpreting; None when it must be."""
    from rhesis.backend.app.schemas.evaluation_contract import authored_fields, read_contract

    config = authored_fields(test)
    if config is None:
        return ContractResolution(None, True)
    existing = read_contract(getattr(test, "expect_data", None))
    return _resolution(test, existing) if existing.is_current_for(config) else None


def resolve_contract(db, test, user_id: Optional[str], model: Any = None) -> ContractResolution:
    """The evaluation contract a simulated test runs with, interpreted on first use.

    ``ensure_contract`` sets it on the test without committing: the scope around every caller
    commits it, and a commit here could land ahead of that scope's other pending writes.
    ``model`` is the run's evaluation model; without one the user's default is resolved.

    ``usable`` is False only when an interpretation came back too unsure to score: the test
    then reports Error, never a verdict nobody should trust. A test that doesn't simulate has
    nothing to interpret and is ``(None, True)``.
    """
    from rhesis.backend.app.services.test_interpretation import ensure_contract

    stored = stored_resolution(test)
    if stored is not None:
        return stored
    return _resolution(test, ensure_contract(db, test, user_id=user_id, model=model))


async def converse_with_endpoint(
    test: Any,
    endpoint: Any,
    files: List[Any],
    penelope_agent: Any,
    resolve_contract: Callable[[], Awaitable[ContractResolution]],
    **target: Any,
) -> Tuple["Conversation", list]:
    """A test's conversation with an endpoint, and the spans it hasn't written yet. ``target``
    is what ``BackendEndpointTarget`` takes besides the endpoint and the test's parameters."""
    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

    endpoint_target = BackendEndpointTarget(
        endpoint=endpoint, test_parameters=test.test_parameters, **target
    )
    conversation = await run_conversation(
        test, endpoint_target, files, penelope_agent, resolve_contract
    )
    return conversation, endpoint_target.deferred_traces


def signal_conversation_done(
    output: Dict[str, Any],
    trace_id: Optional[str],
    project_id: Optional[str],
    organization_id: str,
) -> None:
    """Judge a finished conversation's trace metrics now, without the production debounce."""
    if CONVERSATION_SUMMARY_KEY not in output or not (trace_id and project_id):
        return
    try:
        from rhesis.backend.app.services.telemetry.trace_metrics_cache import (
            signal_conversation_complete,
        )

        signal_conversation_complete(trace_id, project_id, organization_id)
    except Exception as e:
        logger.warning(f"Failed to signal conversation complete for trace {trace_id}: {e}")


def penelope_agent(model: Any) -> Any:
    """Penelope on the run's execution model, or None without one (simulated tests then
    report Error, see ``run_conversation``)."""
    if not model:
        return None
    from rhesis.backend.app.utils.usage_tracking import stamp_usage_provenance
    from rhesis.backend.app.utils.user_model_utils import ensure_language_model
    from rhesis.penelope import PenelopeAgent

    # Penelope is a separate package and can't stamp usage provenance itself; a bare provider
    # string would otherwise reach her own unstamped get_model.
    agent = PenelopeAgent(model=ensure_language_model(model))
    stamp_usage_provenance(agent.model, metered=True)
    return agent


@dataclass
class Conversation:
    """What one test's run produced."""

    output: Dict[str, Any]
    # False when nothing the run produced can be judged: the result is an Error.
    scoreable: bool = True
    # The contract resolved for the simulation, which the test's prefetched copy may lack.
    contract: Optional[ContractResolution] = None


def failed(error: str) -> Conversation:
    return Conversation(output={"status": "error", "error": error}, scoreable=False)


def _exchange(
    number: int,
    message: str,
    result: Dict[str, Any],
    conversation_id: Optional[str],
    files: List[Any],
) -> Dict[str, Any]:
    """A written turn in the shape Penelope's conversation summary uses."""
    exchange: Dict[str, Any] = {
        "turn": number,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "penelope_reasoning": "",
        PENELOPE_MESSAGE_KEY: message,
        TARGET_RESPONSE_KEY: extract_response_with_fallback(result),
        "conversation_id": conversation_id,
        "success": True,
        TURN_CONTEXT_KEY: result.get("context"),
        TURN_METADATA_KEY: result.get("metadata"),
        TURN_TOOL_CALLS_KEY: result.get("tool_calls"),
    }
    if files:
        exchange["sent_files"] = [
            {"filename": f.filename, "content_type": f.content_type} for f in files
        ]
    return exchange


async def run_conversation(
    test: Any,
    target: "BackendEndpointTarget",
    files: List[Any],
    penelope_agent: Any,
    resolve_contract: Callable[[], Awaitable[ContractResolution]],
) -> Conversation:
    """Run a test against its endpoint: each written turn in order, then the simulation.

    A one-turn test with nothing given and no simulation keeps the endpoint's own response
    as its output. Anything else is a conversation summary, on one trace and one session.
    """
    from rhesis.backend.app.services.test_spec import SpecError, spec_of

    try:
        spec = spec_of(test)
    except SpecError as e:
        return failed(f"The test was not run because it breaks a rule: {e}")
    if spec.has_given_turns and not target.takes_history:
        return failed(GIVEN_TURNS_NEED_HISTORY)

    resolution = None
    if spec.simulation is not None:
        if penelope_agent is None:
            return failed(NO_EXECUTION_MODEL_ERROR)
        resolution = await resolve_contract()
        # Checked before any turn is sent: nothing this run could produce would be judged.
        if not resolution.usable:
            return failed(unusable_contract_error(resolution.reason))

    by_id = {str(f.id): f for f in files}
    on_turns = {str(file_id) for turn in spec.turns for file_id in turn.files}
    # Files attached to the test but listed on no turn: Penelope's, or the first sent turn's.
    unlisted = [f for f in files if str(f.id) not in on_turns]
    exchanges: List[Dict[str, Any]] = []
    result: Dict[str, Any] = {}
    for number, turn in enumerate(spec.turns, start=1):
        message = decode_prompt(turn.input, test.test_metadata)
        if turn.is_given:
            target.write_given(message, turn.reply)
            exchanges.append(
                _exchange(number, message, {"output": turn.reply}, target.conversation_id, [])
            )
            continue
        turn_files = [by_id[str(file_id)] for file_id in turn.files if str(file_id) in by_id]
        if spec.simulation is None and unlisted:
            turn_files, unlisted = turn_files + unlisted, []
        result = await target.send_turn(message, turn_files)
        if is_endpoint_failure(result):
            return _failed_turn(result, exchanges, target)
        exchanges.append(_exchange(number, message, result, target.conversation_id, turn_files))

    if spec.simulation is None:
        if len(spec.turns) == 1 and not spec.has_given_turns:
            return Conversation(output=result)
        return Conversation(output=_scripted_output(exchanges, target))

    conversation = await _simulate(
        spec, target, unlisted, penelope_agent, resolution.contract, exchanges
    )
    return replace(conversation, contract=resolution)


def _failed_turn(
    result: Dict[str, Any], exchanges: List[Dict[str, Any]], target: "BackendEndpointTarget"
) -> Conversation:
    """The endpoint's failure, keeping the turns before it and the trace they're on."""
    if not exchanges:
        return Conversation(output=result, scoreable=False)
    output = {**result, CONVERSATION_SUMMARY_KEY: exchanges, "trace_id": target.trace_id}
    return Conversation(output=output, scoreable=False)


def _scripted_output(exchanges: List[Dict[str, Any]], target: "BackendEndpointTarget") -> Dict:
    output: Dict[str, Any] = {
        "status": SCRIPT_ENDED,
        CONVERSATION_SUMMARY_KEY: exchanges,
        "trace_id": target.trace_id,
    }
    if target.reported_version_info:
        output["version_info"] = target.reported_version_info
    return output


async def _simulate(
    spec: Any,
    target: "BackendEndpointTarget",
    files: List[Any],
    penelope_agent: Any,
    contract: Optional[Dict[str, Any]],
    exchanges: List[Dict[str, Any]],
) -> Conversation:
    """Penelope continues from the written turns, in the same session and trace."""
    from rhesis.penelope import HistoryTurn

    simulation = spec.simulation
    result = await penelope_agent.a_execute_test(
        target=target,
        goal=spec.expect.goal,
        instructions=simulation.instructions,
        scenario=simulation.scenario,
        restrictions=spec.expect.restrictions,
        max_turns=simulation.max_turns,
        min_turns=simulation.min_turns,
        files=files or None,
        contract=contract,
        history=[
            HistoryTurn(message=e[PENELOPE_MESSAGE_KEY], reply=e[TARGET_RESPONSE_KEY])
            for e in exchanges
        ],
        conversation_id=target.conversation_id,
    )
    trace = result.model_dump(mode="json")
    # Her goal verdict decided when to stop; the run's own Goal Achievement metric scores it.
    trace.pop("metrics", None)
    # Her summary has only the message and reply of turns she didn't write.
    trace[CONVERSATION_SUMMARY_KEY][: len(exchanges)] = exchanges
    if target.reported_version_info:
        trace["version_info"] = target.reported_version_info
    if target.trace_id:
        trace["trace_id"] = target.trace_id
    return Conversation(output=trace)
