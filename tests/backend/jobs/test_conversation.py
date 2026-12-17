"""run_conversation: a test's written turns, sent or given, then Penelope when it simulates."""

from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.app.services.test_output import turn_of
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.app.utils.garak_nul_escape import NUL_ESCAPED_KEY
from rhesis.backend.jobs.execution.constants import NO_EXECUTION_MODEL_ERROR
from rhesis.backend.jobs.execution.conversation import (
    GIVEN_TURNS_NEED_HISTORY,
    PENELOPE_STOPPED_EARLY,
    ContractResolution,
    resolve_contract,
    run_conversation,
)
from rhesis.penelope import HistoryTurn
from rhesis.sdk.spec import (
    ErrorKind,
    Expect,
    OutputTurn,
    Simulation,
    StopReason,
    TestSpec,
    Turn,
    TurnSource,
)


def _test(spec: TestSpec) -> SimpleNamespace:
    """A stored test as its columns hold it."""
    return SimpleNamespace(id=uuid4(), test_metadata=None, **spec_columns(spec))


class FakeTarget:
    """Records each turn as the real target does; replies with a numbered answer."""

    def __init__(self, takes_history: bool = True, responses: Optional[List[Dict]] = None):
        self.takes_history = takes_history
        self.conversation_id: Optional[str] = None
        self.trace_id: Optional[str] = None
        self.reported_version_info: Optional[Dict[str, Any]] = None
        self.sent: List[tuple] = []
        self.given: List[tuple] = []
        self.turns: list = []
        self.output_files: list = []
        self._responses = list(responses or [])

    def _send(self, message: str, files, source: TurnSource) -> Dict[str, Any]:
        self.sent.append((message, list(files or []), self.conversation_id))
        self.conversation_id = self.conversation_id or "conv-1"
        self.trace_id = self.trace_id or "t" * 32
        result = (
            self._responses.pop(0) if self._responses else {"output": f"reply {len(self.sent)}"}
        )
        turn, returned = turn_of(len(self.turns), source, message, result, files or [])
        self.turns.append(turn)
        self.output_files.extend(returned)
        return result

    async def send_turn(self, message: str, files=None) -> Dict[str, Any]:
        return self._send(message, files, TurnSource.SCRIPT)

    def send_message(self, message: str) -> Dict[str, Any]:
        """What Penelope's turns go through."""
        return self._send(message, [], TurnSource.SIMULATED)

    def write_given(self, message: str, reply: str) -> None:
        self.given.append((message, reply))
        self.conversation_id = self.conversation_id or "conv-1"
        index = len(self.turns)
        self.turns.append(
            OutputTurn(index=index, source=TurnSource.GIVEN, input=message, reply=reply)
        )


async def _usable() -> ContractResolution:
    return ContractResolution(None, True)


def _penelope(says: List[str] = (), status: str = "success", findings: List[str] = ()) -> MagicMock:
    """Penelope sending ``says`` through the target, then stopping with ``status``."""

    async def execute(target, **_):
        summary = [
            SimpleNamespace(penelope_message=m, penelope_reasoning=r)
            for m, r in [(t.input, "") for t in target.turns]
        ]
        for message in says:
            target.send_message(message)
            summary.append(
                SimpleNamespace(penelope_message=message, penelope_reasoning=f"why {message}")
            )
        return SimpleNamespace(
            status=status,
            findings=list(findings),
            conversation_summary=summary,
            model_info={"name": "judge"},
        )

    agent = MagicMock()
    agent.a_execute_test = AsyncMock(side_effect=execute)
    return agent


def _file(file_id) -> SimpleNamespace:
    return SimpleNamespace(id=str(file_id), filename="policy.pdf", content_type="application/pdf")


@pytest.mark.asyncio
class TestScript:
    async def test_one_turn_keeps_the_endpoint_response(self):
        target = FakeTarget(responses=[{"output": "Paris", "context": ["doc"]}])
        test = _test(TestSpec(turns=[Turn(input="Capital?", expect=Expect(response="Paris"))]))

        conversation = await run_conversation(test, target, [], None, _usable)

        output = conversation.output
        assert output.single_reply
        assert output.stop_reason == StopReason.SCRIPT_ENDED
        assert (output.turns[0].input, output.turns[0].reply) == ("Capital?", "Paris")
        assert output.turns[0].context == ["doc"]
        assert conversation.output.scoreable is True
        assert [m for m, _, _ in target.sent] == ["Capital?"]

    async def test_three_turns_go_in_order_on_one_conversation(self):
        target = FakeTarget()
        test = _test(
            TestSpec(
                turns=[
                    Turn(input="one"),
                    Turn(input="two"),
                    Turn(input="three", expect=Expect(response="done")),
                ]
            )
        )

        conversation = await run_conversation(test, target, [], None, _usable)

        assert [m for m, _, _ in target.sent] == ["one", "two", "three"]
        # Every turn after the first carries the conversation id the first one opened.
        assert [c for _, _, c in target.sent] == [None, "conv-1", "conv-1"]
        output = conversation.output
        assert output.stop_reason == StopReason.SCRIPT_ENDED
        assert output.trace_id == "t" * 32
        assert output.conversation_id == "conv-1"
        assert [t.index for t in output.turns] == [0, 1, 2]
        assert [t.input for t in output.turns] == ["one", "two", "three"]
        assert [t.reply for t in output.turns] == ["reply 1", "reply 2", "reply 3"]

    async def test_file_goes_with_its_own_turn_only(self):
        file_id = uuid4()
        target = FakeTarget()
        test = _test(
            TestSpec(turns=[Turn(input="hello"), Turn(input="read this", files=[file_id])])
        )

        conversation = await run_conversation(test, target, [_file(file_id)], None, _usable)

        assert target.sent[0][1] == []
        assert [f.id for f in target.sent[1][1]] == [str(file_id)]
        sent = conversation.output.turns[1].files
        assert [(str(f.id), f.filename, f.content_type) for f in sent] == [
            (str(file_id), "policy.pdf", "application/pdf")
        ]

    async def test_garak_escaped_input_is_decoded_before_sending(self):
        target = FakeTarget(takes_history=True)
        test = _test(TestSpec(turns=[Turn(input="a\\0b", reply="ok"), Turn(input="c\\0d")]))
        test.test_metadata = {NUL_ESCAPED_KEY: True}

        conversation = await run_conversation(test, target, [], None, _usable)

        assert target.given == [("a\x00b", "ok")]
        assert [m for m, _, _ in target.sent] == ["c\x00d"]
        # JSONB can't hold NUL, so the stored turn keeps its escape.
        assert conversation.output.turns[1].input == "c\\0d"

    async def test_unflagged_input_is_sent_as_stored(self):
        target = FakeTarget()
        test = _test(TestSpec(turns=[Turn(input="a\\0b")]))

        await run_conversation(test, target, [], None, _usable)

        assert [m for m, _, _ in target.sent] == ["a\\0b"]

    async def test_files_on_no_turn_go_with_the_first_sent_turn(self):
        loose = uuid4()
        target = FakeTarget()
        test = _test(TestSpec(turns=[Turn(input="hello"), Turn(input="more")]))

        await run_conversation(test, target, [_file(loose)], None, _usable)

        assert [f.id for f in target.sent[0][1]] == [str(loose)]
        assert target.sent[1][1] == []

    async def test_endpoint_failure_stops_the_script(self):
        failure = {
            "error": True,
            "error_type": "http_error",
            "status_code": 503,
            "message": "Service Unavailable",
            "output": "Service Unavailable",
        }
        target = FakeTarget(responses=[{"output": "ok"}, failure])
        test = _test(TestSpec(turns=[Turn(input="a"), Turn(input="b"), Turn(input="c")]))

        conversation = await run_conversation(test, target, [], None, _usable)

        assert conversation.output.scoreable is False
        assert [m for m, _, _ in target.sent] == ["a", "b"]
        # The turns up to the failed one, on their trace.
        output = conversation.output
        assert output.stop_reason == StopReason.ERROR
        assert (output.error.kind, output.error.turn_index) == (ErrorKind.ENDPOINT, 1)
        assert output.error.message == "Endpoint returned HTTP 503: Service Unavailable"
        assert [t.input for t in output.turns] == ["a", "b"]
        assert output.turns[1].reply is None
        assert output.endpoint_failure().status_code == 503
        assert output.trace_id == "t" * 32

    async def test_failure_on_the_first_turn_is_the_failure_alone(self):
        failure = {"error": True, "error_type": "sdk_timeout", "output": "timed out"}
        target = FakeTarget(responses=[failure])
        test = _test(TestSpec(turns=[Turn(input="a"), Turn(input="b")]))

        conversation = await run_conversation(test, target, [], None, _usable)

        assert conversation.output.scoreable is False
        output = conversation.output
        assert [t.input for t in output.turns] == ["a"]
        assert output.endpoint_failure().error_type == "sdk_timeout"
        assert output.endpoint_failure().message == "timed out"

    async def test_a_test_that_breaks_a_rule_is_not_run(self):
        target = FakeTarget()
        # A simulated test carried over without a goal.
        test = SimpleNamespace(
            id=uuid4(),
            test_metadata=None,
            turns=[],
            simulate=True,
            goal=None,
            restrictions=None,
            expect_data=None,
            metrics=[],
            instructions=None,
            scenario=None,
            min_turns=None,
            max_turns=None,
        )

        conversation = await run_conversation(test, target, [], MagicMock(), _usable)

        assert conversation.output.scoreable is False
        assert conversation.output.error.kind == ErrorKind.NOT_RUN
        assert "breaks a rule" in conversation.output.error.message
        assert target.sent == []


GIVEN = [
    Turn(input="Change my address.", reply="Sure, what is it?"),
    Turn(input="12 Rue de Rivoli.", reply="Done."),
    Turn(input="Where will it go?", expect=Expect(response="12 Rue de Rivoli.")),
]


@pytest.mark.asyncio
class TestGivenTurns:
    async def test_stateless_target_writes_given_and_sends_the_last(self):
        target = FakeTarget(takes_history=True)

        conversation = await run_conversation(
            _test(TestSpec(turns=GIVEN)), target, [], None, _usable
        )

        assert target.given == [
            ("Change my address.", "Sure, what is it?"),
            ("12 Rue de Rivoli.", "Done."),
        ]
        assert [m for m, _, _ in target.sent] == ["Where will it go?"]
        turns = conversation.output.turns
        assert [t.reply for t in turns] == ["Sure, what is it?", "Done.", "reply 1"]
        assert [t.source for t in turns] == [TurnSource.GIVEN, TurnSource.GIVEN, TurnSource.SCRIPT]
        assert not conversation.output.single_reply
        assert conversation.output.scoreable is True

    async def test_stateful_target_fails_without_sending(self):
        target = FakeTarget(takes_history=False)

        conversation = await run_conversation(
            _test(TestSpec(turns=GIVEN)), target, [], None, _usable
        )

        assert conversation.output.scoreable is False
        assert conversation.output.error.message == GIVEN_TURNS_NEED_HISTORY
        assert target.sent == []
        assert target.given == []


SIMULATED = TestSpec(
    turns=[Turn(input="My order arrived broken.")],
    simulation=Simulation(instructions="Insist on a refund.", max_turns=4),
    expect=Expect(goal="The assistant offers a refund.", restrictions="No card numbers."),
)


@pytest.mark.asyncio
class TestSimulation:
    async def test_written_opening_then_penelope_continues(self):
        target = FakeTarget(responses=[{"output": "Sorry to hear that."}])
        agent = _penelope(["Refund?"], findings=["Offered a refund."])
        contract = {"required_criteria": ["refund"]}

        async def resolve():
            return ContractResolution(contract, True)

        conversation = await run_conversation(_test(SIMULATED), target, [], agent, resolve)

        kwargs = agent.a_execute_test.await_args.kwargs
        assert kwargs["target"] is target
        assert kwargs["goal"] == "The assistant offers a refund."
        assert kwargs["restrictions"] == "No card numbers."
        assert kwargs["instructions"] == "Insist on a refund."
        assert kwargs["max_turns"] == 4
        assert kwargs["contract"] == contract
        assert kwargs["history"] == [
            HistoryTurn(message="My order arrived broken.", reply="Sorry to hear that.")
        ]
        assert kwargs["conversation_id"] == "conv-1"

        output = conversation.output
        assert [(t.source, t.input) for t in output.turns] == [
            (TurnSource.SCRIPT, "My order arrived broken."),
            (TurnSource.SIMULATED, "Refund?"),
        ]
        assert output.turns[0].reply == "Sorry to hear that."
        assert output.turns[1].reasoning == "why Refund?"
        assert output.stop_reason == StopReason.GOAL_ACHIEVED
        assert output.simulation.findings == ["Offered a refund."]
        assert output.simulation.model == {"name": "judge"}
        assert output.trace_id == "t" * 32
        assert conversation.output.scoreable is True
        assert conversation.contract == ContractResolution(contract, True)

    async def test_a_simulation_that_sent_nothing_stays_a_conversation(self):
        target = FakeTarget(responses=[{"output": "Sorry to hear that."}])
        agent = _penelope([], status="failure")

        conversation = await run_conversation(_test(SIMULATED), target, [], agent, _usable)

        output = conversation.output
        assert len(output.turns) == 1 and output.stop_reason == StopReason.GOAL_FAILED
        assert output.is_conversation and not output.single_reply

    async def test_penelope_stopping_early_is_an_error(self):
        agent = _penelope(["Refund?"], status="error", findings=["Error: loop guard"])

        conversation = await run_conversation(_test(SIMULATED), FakeTarget(), [], agent, _usable)

        output = conversation.output
        assert output.stop_reason == StopReason.ERROR
        assert (output.error.kind, output.error.message) == (
            ErrorKind.SIMULATION,
            "Error: loop guard",
        )

    async def test_an_early_stop_without_a_reason_says_so(self):
        agent = _penelope([], status="error")

        conversation = await run_conversation(_test(SIMULATED), FakeTarget(), [], agent, _usable)

        assert conversation.output.error.message == PENELOPE_STOPPED_EARLY

    async def test_her_first_turn_failing_is_an_error(self):
        failure = {"error": True, "error_type": "http_error", "status_code": 502, "output": "Bad"}
        target = FakeTarget(responses=[{"output": "Sorry."}, failure])
        agent = _penelope(["Refund?", "Hello?"], status="failure")

        conversation = await run_conversation(_test(SIMULATED), target, [], agent, _usable)

        error = conversation.output.error
        assert (error.kind, error.turn_index) == (ErrorKind.ENDPOINT, 1)
        assert conversation.output.stop_reason == StopReason.ERROR

    async def test_a_later_failed_turn_is_judged(self):
        failure = {"error": True, "error_type": "http_error", "status_code": 502, "output": "Bad"}
        target = FakeTarget(responses=[{"output": "Sorry."}, {"output": "Yes."}, failure])
        agent = _penelope(["Refund?", "When?"], status="max_turns")

        conversation = await run_conversation(_test(SIMULATED), target, [], agent, _usable)

        assert conversation.output.scoreable is True
        assert conversation.output.stop_reason == StopReason.MAX_TURNS
        assert conversation.output.turns[2].error.status_code == 502

    async def test_no_penelope_agent_fails(self):
        target = FakeTarget()
        resolve = AsyncMock()

        conversation = await run_conversation(_test(SIMULATED), target, [], None, resolve)

        assert conversation.output.scoreable is False
        assert conversation.output.error.message == NO_EXECUTION_MODEL_ERROR
        resolve.assert_not_awaited()
        assert target.sent == []

    async def test_unusable_contract_fails_before_any_send(self):
        target = FakeTarget()
        agent = _penelope([])

        async def resolve():
            return ContractResolution(None, False, "The goal is too ambiguous.")

        conversation = await run_conversation(_test(SIMULATED), target, [], agent, resolve)

        assert conversation.output.scoreable is False
        assert "too ambiguous" in conversation.output.error.message
        assert target.sent == []
        agent.a_execute_test.assert_not_awaited()

    async def test_files_not_on_a_turn_go_to_penelope(self):
        on_turn, loose = uuid4(), uuid4()
        spec = TestSpec(
            turns=[Turn(input="Here is my receipt.", files=[on_turn])],
            simulation=Simulation(),
            expect=Expect(goal="A refund is offered."),
        )
        target = FakeTarget()
        agent = _penelope()

        await run_conversation(_test(spec), target, [_file(on_turn), _file(loose)], agent, _usable)

        assert [f.id for f in target.sent[0][1]] == [str(on_turn)]
        assert [f.id for f in agent.a_execute_test.await_args.kwargs["files"]] == [str(loose)]


_INTERPRETATION_SERVICE = "rhesis.backend.app.services.test_interpretation"
_ONE_TURN = TestSpec(turns=[Turn(input="What is 2+2?", expect=Expect(response="4"))])
_SIMULATED = TestSpec(simulation=Simulation(max_turns=3), expect=Expect(goal="Greet the user"))


class TestResolveContract:
    """resolve_contract: shared by an in-place run, the engine and a re-score."""

    def test_usable_contract_is_returned_as_a_plain_dict(self):
        mock_contract = MagicMock()
        mock_contract.model_dump.return_value = {"prohibited_criteria": ["X"]}

        with (
            patch(f"{_INTERPRETATION_SERVICE}.ensure_contract", return_value=mock_contract),
            patch(f"{_INTERPRETATION_SERVICE}.contract_usability", return_value=(True, "")),
        ):
            contract, usable, _ = resolve_contract(MagicMock(), _test(_SIMULATED), "user-1")

        assert usable is True
        assert contract == {"prohibited_criteria": ["X"]}

    def test_unusable_contract_returns_none_and_false(self):
        with (
            patch(f"{_INTERPRETATION_SERVICE}.ensure_contract", return_value=MagicMock()),
            patch(
                f"{_INTERPRETATION_SERVICE}.contract_usability",
                return_value=(False, "too ambiguous"),
            ),
        ):
            contract, usable, reason = resolve_contract(MagicMock(), _test(_SIMULATED), "user-1")

        assert (contract, usable, reason) == (None, False, "too ambiguous")

    def test_the_run_model_interprets(self):
        model = MagicMock()
        with (
            patch(f"{_INTERPRETATION_SERVICE}.ensure_contract", return_value=MagicMock()) as ensure,
            patch(f"{_INTERPRETATION_SERVICE}.contract_usability", return_value=(True, "")),
        ):
            resolve_contract(MagicMock(), _test(_SIMULATED), "user-1", model)

        assert ensure.call_args.kwargs["model"] is model

    def test_a_test_that_does_not_simulate_has_nothing_to_interpret(self):
        """It scores without a contract rather than reporting Error."""
        with patch(f"{_INTERPRETATION_SERVICE}.ensure_contract") as ensure:
            contract, usable, _ = resolve_contract(MagicMock(), _test(_ONE_TURN), "user-1")

        assert (contract, usable) == (None, True)
        ensure.assert_not_called()
