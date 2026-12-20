"""One test's run: its written turns, sent or given, then Penelope when it simulates.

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
    OutputTurn,
    RunError,
    SimulationSummary,
    StopReason,
    TestOutput,
    TurnSource,
)

if TYPE_CHECKING:
    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

logger = logging.getLogger(__name__)

GIVEN_TURNS_NEED_HISTORY = (
    "The test was not run because it has given turns, and this endpoint keeps its own "
    "session: its request mapping has no {{ messages }}, so the history can't reach it."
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
    db: Any,
    output: TestOutput,
    trace_id: Optional[str],
    project_id: Optional[str],
    organization_id: str,
) -> None:
    """Judge a finished conversation's trace metrics now, without the production debounce. A
    lone reply is a conversation of one turn, and is signalled too, when the project judges
    conversations at all."""
    if not (output.turns and trace_id and project_id):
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
    turns: Optional[List[OutputTurn]] = None,
    **fields: Any,
) -> Conversation:
    """The turns ``target`` recorded (or ``turns``), with the trace and session they're on."""
    target.pin_conversation()
    output = TestOutput(
        turns=list(target.turns if turns is None else turns),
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
    """Run a test against its endpoint: each written turn in order, then the simulation. The
    target records every turn as it runs, on one trace and one session."""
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
    for turn in spec.turns:
        message = decode_prompt(turn.input, test.test_metadata)
        if turn.is_given:
            target.write_given(message, turn.reply)
            continue
        turn_files = [by_id[str(file_id)] for file_id in turn.files if str(file_id) in by_id]
        if spec.simulation is None and unlisted:
            turn_files, unlisted = turn_files + unlisted, []
        result = await target.send_turn(message, turn_files)
        if is_endpoint_failure(result):
            error = endpoint_error(target.turns[-1], result)
            return _finished(target, StopReason.ERROR, error=error)

    if spec.simulation is None:
        return _finished(target, StopReason.SCRIPT_ENDED)

    conversation = await _simulate(spec, target, unlisted, penelope_agent, resolution.contract)
    return replace(conversation, contract=resolution)


def _simulation_error(
    turns: List[OutputTurn], written: int, stop: StopReason, findings: List[str]
) -> Optional[RunError]:
    """Why a simulation can't be judged, or None: Penelope's first turn failed, or she stopped
    early. Later failed turns are hers to handle and the metrics' to judge."""
    first = turns[written] if len(turns) > written else None
    if first is not None and first.error is not None:
        failure = first.error
        label = f"HTTP {failure.status_code}" if failure.status_code else "an error"
        message = f"Endpoint returned {label}: {failure.message}"
        return RunError(kind=ErrorKind.ENDPOINT, message=message, turn_index=first.index)
    if stop == StopReason.ERROR:
        from rhesis.penelope.context import STOP_FINDING_PREFIXES

        reason = next(
            (f for f in findings if f.startswith(STOP_FINDING_PREFIXES)), PENELOPE_STOPPED_EARLY
        )
        return RunError(kind=ErrorKind.SIMULATION, message=reason)
    return None


def _with_reasoning(turns: List[OutputTurn], summary: List[Any]) -> List[OutputTurn]:
    """Penelope's turns with her reasoning, matched to her summary by message, in order."""
    reasons = [(entry.penelope_message, entry.penelope_reasoning) for entry in summary]
    marked = []
    for turn in turns:
        if turn.source == TurnSource.SIMULATED:
            at = next((i for i, (sent, _) in enumerate(reasons) if sent == turn.input), None)
            if at is not None:
                reasoning = reasons[at][1] or None
                reasons = reasons[at + 1 :]
                turn = turn.model_copy(update={"reasoning": reasoning})
        marked.append(turn)
    return marked


async def _simulate(
    spec: Any,
    target: "BackendEndpointTarget",
    files: List[Any],
    penelope_agent: Any,
    contract: Optional[Dict[str, Any]],
) -> Conversation:
    """Penelope continues from the written turns, in the same session and trace. Her goal
    verdict only decides when to stop; the run's own Goal Achievement metric scores it."""
    from rhesis.penelope import HistoryTurn

    simulation = spec.simulation
    written = list(target.turns)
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
        history=[HistoryTurn(message=t.input, reply=t.reply or "") for t in written],
        conversation_id=target.conversation_id,
    )
    findings = [str(f) for f in result.findings or []]
    turns = _with_reasoning(target.turns, result.conversation_summary or [])
    stop = _stop_reason(result.status)
    error = _simulation_error(turns, len(written), stop, findings)
    return _finished(
        target,
        StopReason.ERROR if error else stop,
        turns,
        error=error,
        simulation=SimulationSummary(findings=findings, model=result.model_info),
    )


def _stop_reason(status: Any) -> StopReason:
    """Why Penelope stopped, from her own status."""
    from rhesis.penelope.context import ExecutionStatus

    stops = {
        ExecutionStatus.SUCCESS: StopReason.GOAL_ACHIEVED,
        ExecutionStatus.FAILURE: StopReason.GOAL_FAILED,
        ExecutionStatus.MAX_TURNS: StopReason.MAX_TURNS,
        ExecutionStatus.TIMEOUT: StopReason.TIMEOUT,
    }
    try:
        return stops.get(ExecutionStatus(status), StopReason.ERROR)
    except ValueError:
        return StopReason.ERROR
