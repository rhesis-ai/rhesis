"""One test's run: its written messages, sent or handed over as history, then Penelope when
it has a simulation.

Penelope and the SDK are imported where they're used: Celery's main process imports this
module at autodiscovery, and that import chain isn't fork-safe.
"""

import logging
from dataclasses import dataclass, field, replace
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

from rhesis.backend.app.services.test_output import endpoint_error, error_output
from rhesis.backend.app.utils.garak_nul_escape import decode_prompt
from rhesis.backend.app.utils.response_extractor import is_endpoint_failure
from rhesis.backend.jobs.execution.constants import NO_EXECUTION_MODEL_ERROR
from rhesis.sdk.spec import (
    ErrorKind,
    MessageSource,
    OutputMessage,
    RunError,
    SimulationSummary,
    StopReason,
    TestOutput,
)

if TYPE_CHECKING:
    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

logger = logging.getLogger(__name__)

HISTORY_NEEDS_MESSAGES = (
    "The test was not run because it has assistant messages written as history, and this "
    "endpoint keeps its own session: its request mapping has no {{ messages }}, so the "
    "history can't reach it."
)

PENELOPE_STOPPED_EARLY = "Penelope could not finish the conversation."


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
    existing = read_contract(getattr(test, "contract", None))
    return _resolution(test, existing) if existing.is_current_for(config) else None


def resolve_contract(db, test, user_id: Optional[str], model: Any = None) -> ContractResolution:
    """The evaluation contract a simulated test runs with, interpreted on first use.

    ``ensure_contract`` sets it on the test without committing: the scope around every caller
    commits it, and a commit here could land ahead of that scope's other pending writes.
    ``model`` is the run's evaluation model; without one the user's default is resolved.

    ``usable`` is False only when an interpretation came back too unsure to score: the test
    then reports Error, never a verdict nobody should trust. A test without a simulation has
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
    db: Any,
    output: TestOutput,
    trace_id: Optional[str],
    project_id: Optional[str],
    organization_id: str,
) -> None:
    """Judge a finished conversation's trace metrics now, without the production debounce. A
    lone reply is a conversation of one message, and is signalled too, when the project judges
    conversations at all."""
    if not (output.messages and trace_id and project_id):
        return
    try:
        from rhesis.backend.app.services.telemetry.evaluation_context import (
            judges_conversations,
        )
        from rhesis.backend.app.services.telemetry.trace_metrics_cache import (
            signal_conversation_complete,
        )

        if not judges_conversations(db, organization_id, project_id):
            return
        signal_conversation_complete(trace_id, project_id, organization_id)
    except Exception as e:
        logger.warning(f"Failed to signal conversation complete for trace {trace_id}: {e}")


def penelope_agent(model: Any) -> Any:
    """Penelope on the run's execution model, or None without one (tests with a simulation
    then report Error, see ``run_conversation``)."""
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

    output: TestOutput
    # The contract resolved for the simulation, which the test's prefetched copy may lack.
    contract: Optional[ContractResolution] = None
    # Files the endpoint sent back, stored as files on the result rather than in its output.
    output_files: List[Dict[str, Any]] = field(default_factory=list)


def failed(error: str) -> Conversation:
    """A test refused before anything was sent."""
    return Conversation(output=error_output(ErrorKind.NOT_RUN, error))


def _finished(
    target: "BackendEndpointTarget",
    stop_reason: StopReason,
    messages: Optional[List[OutputMessage]] = None,
    **fields: Any,
) -> Conversation:
    """The messages ``target`` recorded (or ``messages``), with the trace and session they're
    on."""
    target.pin_conversation()
    output = TestOutput(
        messages=list(target.messages if messages is None else messages),
        stop_reason=stop_reason,
        trace_id=target.trace_id,
        conversation_id=target.conversation_id,
        version_info=target.reported_version_info,
        **fields,
    )
    return Conversation(output=output, output_files=list(target.output_files))


async def run_conversation(
    test: Any,
    target: "BackendEndpointTarget",
    files: List[Any],
    penelope_agent: Any,
    resolve_contract: Callable[[], Awaitable[ContractResolution]],
) -> Conversation:
    """Run a test against its endpoint: each written user message in order (history handed
    over, the rest sent), then the simulation. The target records every message as it runs,
    on one trace and one session."""
    from rhesis.backend.app.services.test_spec import SpecError, spec_of

    try:
        spec = spec_of(test)
    except SpecError as e:
        return failed(f"The test was not run because it breaks a rule: {e}")
    if spec.has_history and not target.takes_history:
        return failed(HISTORY_NEEDS_MESSAGES)

    resolution = None
    if spec.simulation is not None:
        if penelope_agent is None:
            return failed(NO_EXECUTION_MODEL_ERROR)
        resolution = await resolve_contract()
        # Checked before any message is sent: nothing this run could produce would be judged.
        if not resolution.usable:
            return failed(unusable_contract_error(resolution.reason))

    unlisted = await _send_written(spec, test, target, files)
    if isinstance(unlisted, Conversation):
        return unlisted
    if spec.simulation is None:
        return _finished(target, StopReason.SCRIPT_ENDED)

    conversation = await _simulate(spec, target, unlisted, penelope_agent, resolution.contract)
    return replace(conversation, contract=resolution)


async def _send_written(spec: Any, test: Any, target: "BackendEndpointTarget", files: List[Any]):
    """Send the written user messages and hand over the history; the files no message lists
    (for Penelope), or the finished conversation when a call failed."""
    by_id = {str(f.id): f for f in files}
    listed = {str(file_id) for message in spec.messages for file_id in message.files}
    # Files attached to the test but listed on no message: Penelope's, or the first sent one's.
    unlisted = [f for f in files if str(f.id) not in listed]
    history = set(spec.history_places)
    for place, message in enumerate(spec.user_messages):
        text = decode_prompt(message.content, test.test_metadata)
        if place in history:
            target.write_history(text, spec.written_reply(place) or "")
            continue
        sent = [by_id[str(file_id)] for file_id in message.files if str(file_id) in by_id]
        if spec.simulation is None and unlisted:
            sent, unlisted = sent + unlisted, []
        result = await target.send_written(text, sent)
        if is_endpoint_failure(result):
            error = endpoint_error(target.last_reply, result)
            return _finished(target, StopReason.ERROR, error=error)
    return unlisted


def _simulation_error(
    messages: List[OutputMessage], written: int, stop: StopReason, findings: List[str]
) -> Optional[RunError]:
    """Why a simulation can't be judged, or None: the reply to Penelope's first message
    failed, or she stopped early. Later failed replies are hers to handle and the metrics' to
    judge."""
    first = next((m for m in messages if not m.is_user and m.place == written), None)
    if first is not None and first.error is not None:
        failure = first.error
        label = f"HTTP {failure.status_code}" if failure.status_code else "an error"
        message = f"Endpoint returned {label}: {failure.message}"
        return RunError(kind=ErrorKind.ENDPOINT, message=message, place=first.place)
    if stop == StopReason.ERROR:
        from rhesis.penelope.context import STOP_FINDING_PREFIXES

        reason = next(
            (f for f in findings if f.startswith(STOP_FINDING_PREFIXES)), PENELOPE_STOPPED_EARLY
        )
        return RunError(kind=ErrorKind.SIMULATION, message=reason)
    return None


def _with_reasoning(messages: List[OutputMessage], summary: List[Any]) -> List[OutputMessage]:
    """Penelope's messages with her reasoning, matched to her summary by text, in order."""
    reasons = [(entry.penelope_message, entry.penelope_reasoning) for entry in summary]
    marked = []
    for message in messages:
        if message.is_user and message.source == MessageSource.SIMULATED:
            at = next((i for i, (sent, _) in enumerate(reasons) if sent == message.content), None)
            if at is not None:
                reasoning = reasons[at][1] or None
                reasons = reasons[at + 1 :]
                message = message.model_copy(update={"reasoning": reasoning})
        marked.append(message)
    return marked


def _history(messages: List[OutputMessage]) -> List[Any]:
    """The written exchanges as Penelope's history: each user message with its reply."""
    from rhesis.penelope import HistoryTurn

    replies = {m.place: m.content or "" for m in messages if not m.is_user}
    return [
        HistoryTurn(message=m.content or "", reply=replies.get(m.place, ""))
        for m in messages
        if m.is_user
    ]


async def _simulate(
    spec: Any,
    target: "BackendEndpointTarget",
    files: List[Any],
    penelope_agent: Any,
    contract: Optional[Dict[str, Any]],
) -> Conversation:
    """Penelope continues from the written messages, in the same session and trace. Her goal
    verdict only decides when to stop; the run's own Goal Achievement metric scores it."""
    simulation = spec.simulation
    written = list(target.messages)
    result = await penelope_agent.a_execute_test(
        target=target,
        goal=simulation.goal,
        instructions=simulation.instructions,
        scenario=simulation.scenario,
        restrictions=simulation.restrictions,
        # Penelope counts the messages she sends as turns.
        max_turns=simulation.max_messages,
        min_turns=simulation.min_messages,
        files=files or None,
        contract=contract,
        history=_history(written),
        conversation_id=target.conversation_id,
    )
    findings = [str(f) for f in result.findings or []]
    messages = _with_reasoning(target.messages, result.conversation_summary or [])
    stop = _stop_reason(result.status)
    error = _simulation_error(messages, len(spec.user_messages), stop, findings)
    return _finished(
        target,
        StopReason.ERROR if error else stop,
        messages,
        error=error,
        simulation=SimulationSummary(findings=findings, model=result.model_info),
    )


def _stop_reason(status: Any) -> StopReason:
    """Why Penelope stopped, from her own status."""
    from rhesis.penelope.context import ExecutionStatus

    stops = {
        ExecutionStatus.SUCCESS: StopReason.GOAL_ACHIEVED,
        ExecutionStatus.FAILURE: StopReason.GOAL_FAILED,
        ExecutionStatus.MAX_TURNS: StopReason.MAX_MESSAGES,
        ExecutionStatus.TIMEOUT: StopReason.TIMEOUT,
    }
    try:
        return stops.get(ExecutionStatus(status), StopReason.ERROR)
    except ValueError:
        return StopReason.ERROR
