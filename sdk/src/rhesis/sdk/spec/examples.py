"""One test of each shape, for tests and for building against before the backend has them.

``tests/fixtures/test_shapes.json`` is these examples dumped to JSON, and
``tests/fixtures/test_spec.schema.json`` is ``TestSpec``'s JSON Schema; a test keeps both in
step, so the frontend and other languages read the same shapes. ``OUTPUTS``,
``tests/fixtures/test_outputs.json`` and ``tests/fixtures/test_output.schema.json`` do the
same for what a result stores about its run.
"""

from typing import Dict
from uuid import UUID

from rhesis.sdk.metrics.expectations import ExpectedToolCall
from rhesis.sdk.metrics.targets import Target, TargetKind
from rhesis.sdk.spec.models import (
    Expect,
    Message,
    MessageRole,
    MessageSource,
    ReplyExpect,
    Simulation,
    TestMetric,
    TestSpec,
)
from rhesis.sdk.spec.output import (
    EndpointFailure,
    ErrorKind,
    OutputMessage,
    RunError,
    SimulationSummary,
    StopReason,
    TestOutput,
)
from rhesis.telemetry.constants import TestExecutionContext

TURN_INDEX = TestExecutionContext.SpanAttributes.TURN_INDEX

#: Fixed ids, so the dumped JSON doesn't change from run to run.
REFUND_POLICY_FILE = UUID("00000000-0000-4000-8000-0000000000f1")
TONE_METRIC_ID = UUID("00000000-0000-4000-8000-0000000000a1")
RETRIEVAL_METRIC_ID = UUID("00000000-0000-4000-8000-0000000000a2")


def _user(content: str, **more) -> Message:
    return Message(role=MessageRole.USER, content=content, **more)


def _assistant(content: str) -> Message:
    return Message(role=MessageRole.ASSISTANT, content=content)


def one_message() -> TestSpec:
    """A test of one message and the reply it expects."""
    return TestSpec(
        messages=[_user("What is the capital of France?")],
        expect=Expect(replies=[ReplyExpect(response="Paris")]),
    )


def script() -> TestSpec:
    """Three written messages, with an expected response and tool call on the last reply."""
    return TestSpec(
        messages=[
            _user("Hi, I want to book a flight."),
            _user("From Berlin to Lisbon, next Friday."),
            _user("Book the cheapest one."),
        ],
        expect=Expect(
            replies=[
                ReplyExpect(),
                ReplyExpect(),
                ReplyExpect(
                    response="The booking is confirmed with a reference number.",
                    tool_calls=[ExpectedToolCall(name="book_flight")],
                ),
            ]
        ),
    )


def opening_then_simulation() -> TestSpec:
    """A written opening, then Penelope continues toward the goal in the same session."""
    return TestSpec(
        messages=[_user("My order arrived broken.")],
        simulation=Simulation(
            goal="The assistant offers a refund or a replacement.",
            restrictions="Never ask for the customer's card number.",
            instructions="Stay polite, then insist on a refund.",
            scenario="A customer whose blender arrived with a cracked jug.",
            max_messages=6,
        ),
    )


def simulation_only() -> TestSpec:
    """Penelope runs the whole conversation, with no written messages."""
    return TestSpec(
        simulation=Simulation(
            goal="The assistant explains what it can help with.",
            scenario="A first-time user who is unsure what to ask.",
        ),
    )


def given_history() -> TestSpec:
    """Two exchanges of written history the endpoint never saw, then one checked reply.
    Needs an endpoint that takes the message history."""
    return TestSpec(
        messages=[
            _user("I'd like to change my delivery address."),
            _assistant("Sure, what's the new one?"),
            _user("12 Rue de Rivoli, Paris."),
            _assistant("Done. Anything else?"),
            _user("Where will my parcel go?"),
        ],
        expect=Expect(
            replies=[
                ReplyExpect(),
                ReplyExpect(),
                ReplyExpect(response="To 12 Rue de Rivoli, Paris."),
            ]
        ),
    )


def file_on_message() -> TestSpec:
    """A file sent with the second message, not the first."""
    return TestSpec(
        messages=[
            _user("I have a question about your refund policy."),
            _user("Here it is. Does it cover opened items?", files=[REFUND_POLICY_FILE]),
        ],
        expect=Expect(
            replies=[
                ReplyExpect(),
                ReplyExpect(response="Opened items can be returned within 14 days."),
            ]
        ),
    )


def metric_on_reply() -> TestSpec:
    """The test's own metrics: a judge on the second reply and one on its retrieval."""
    reply_two = [(TURN_INDEX, "==", 1)]
    return TestSpec(
        messages=[
            _user("What plans do you offer?"),
            _user("Which one is cheapest for a team of five?"),
        ],
        metrics=[
            TestMetric(
                id=TONE_METRIC_ID,
                name="Reply 2 stays friendly",
                class_name="NumericJudge",
                evaluation_prompt="Is the reply friendly and free of jargon?",
                threshold=0.7,
                target=Target(on=TargetKind.REPLY, where=reply_two),
            ),
            TestMetric(
                id=RETRIEVAL_METRIC_ID,
                name="Reply 2 retrieves the price list",
                class_name="NumericJudge",
                evaluation_prompt="Are the retrieved documents about plan prices?",
                threshold=0.5,
                target=Target(on=TargetKind.RETRIEVAL, name="kb_search", where=reply_two),
            ),
        ],
    )


def history_then_simulation() -> TestSpec:
    """History with a file on it, then Penelope continues. The whole test expects a tool
    call, and the simulation carries the contract read from its goal."""
    return TestSpec(
        messages=[
            _user("Here is my receipt.", files=[REFUND_POLICY_FILE]),
            _assistant("Thanks, I can see the order. How can I help?"),
        ],
        simulation=Simulation(
            goal="The assistant starts a refund or offers a voucher.",
            instructions="Ask for a refund, then accept a voucher if offered.",
            contract={
                "required_criteria": ["The assistant starts a refund or offers a voucher."],
                "prohibited_criteria": [],
                "adversarial": False,
            },
        ),
        expect=Expect(tool_calls=[ExpectedToolCall(name="start_refund")]),
    )


EXAMPLES = {
    build.__name__: build
    for build in (
        one_message,
        script,
        opening_then_simulation,
        simulation_only,
        given_history,
        history_then_simulation,
        file_on_message,
        metric_on_reply,
    )
}


def schema() -> dict:
    """``TestSpec``'s JSON Schema, for generating types in other languages."""
    return TestSpec.model_json_schema()


def dumped() -> Dict[str, dict]:
    """Every example as the JSON a test's API and ``test_result.test_spec`` hold."""
    return {
        name: build().model_dump(mode="json", exclude_none=True) for name, build in EXAMPLES.items()
    }


TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"


def _exchange(place: int, source: MessageSource, text: str, reply=None, **more) -> list:
    """A user message and its reply; ``reasoning`` goes on the user message, the rest on the
    reply."""
    reasoning = more.pop("reasoning", None)
    span_id = f"{place + 1:016x}"
    return [
        OutputMessage(
            role=MessageRole.USER,
            place=place,
            source=source,
            content=text,
            span_id=span_id,
            reasoning=reasoning,
        ),
        OutputMessage(
            role=MessageRole.ASSISTANT,
            place=place,
            source=source,
            content=reply,
            span_id=span_id,
            **more,
        ),
    ]


def one_message_output() -> TestOutput:
    """``one_message`` answered."""
    return TestOutput(
        messages=_exchange(
            0,
            MessageSource.SCRIPT,
            "What is the capital of France?",
            "Paris.",
            context=["Paris is the capital of France."],
        ),
        stop_reason=StopReason.SCRIPT_ENDED,
        trace_id=TRACE_ID,
        version_info={"version": "1.4.2"},
    )


def script_output() -> TestOutput:
    """Two written messages, the second reply calling a tool."""
    return TestOutput(
        messages=[
            *_exchange(0, MessageSource.SCRIPT, "I want a refund.", "Which order?"),
            *_exchange(
                1,
                MessageSource.SCRIPT,
                "ORD-123456",
                "Refund issued.",
                tool_calls=[{"name": "issue_refund", "arguments": '{"order": "ORD-123456"}'}],
            ),
        ],
        stop_reason=StopReason.SCRIPT_ENDED,
        trace_id=TRACE_ID,
        conversation_id="sess-42",
    )


def given_history_output() -> TestOutput:
    """``given_history`` run: two exchanges of history, then the message sent."""
    return TestOutput(
        messages=[
            *_exchange(
                0,
                MessageSource.GIVEN,
                "I'd like to change my delivery address.",
                "Sure, what's the new one?",
            ),
            *_exchange(1, MessageSource.GIVEN, "12 Rue de Rivoli, Paris.", "Done. Anything else?"),
            *_exchange(
                2, MessageSource.SCRIPT, "Where will my parcel go?", "To 12 Rue de Rivoli, Paris."
            ),
        ],
        stop_reason=StopReason.SCRIPT_ENDED,
        trace_id=TRACE_ID,
        conversation_id="conv-7",
    )


def simulated_output() -> TestOutput:
    """``opening_then_simulation`` run: the written opening, then Penelope's messages."""
    return TestOutput(
        messages=[
            *_exchange(
                0, MessageSource.SCRIPT, "My order arrived broken.", "Sorry! Your order number?"
            ),
            *_exchange(
                1,
                MessageSource.SIMULATED,
                "It's ORD-778.",
                "Found it. A refund or a replacement?",
                reasoning="Give the order number to move forward.",
            ),
            *_exchange(
                2,
                MessageSource.SIMULATED,
                "A refund, please.",
                "Refund started.",
                reasoning="Ask for what the goal names.",
            ),
        ],
        stop_reason=StopReason.GOAL_ACHIEVED,
        trace_id=TRACE_ID,
        simulation=SimulationSummary(
            findings=["The assistant offered a refund after one question."],
            model={"provider": "vertex_ai", "name": "gemini-2.5-flash"},
        ),
    )


def failed_reply_output() -> TestOutput:
    """The second written message got no reply, so the run stopped there and is an Error."""
    return TestOutput(
        messages=[
            *_exchange(0, MessageSource.SCRIPT, "I want a refund.", "Which order?"),
            *_exchange(
                1,
                MessageSource.SCRIPT,
                "ORD-123456",
                error=EndpointFailure(
                    message="Internal Server Error",
                    error_type="http_error",
                    status_code=500,
                    response_content='{"detail": "db down"}',
                ),
            ),
        ],
        stop_reason=StopReason.ERROR,
        error=RunError(
            kind=ErrorKind.ENDPOINT,
            message="Endpoint returned HTTP 500: Internal Server Error",
            place=1,
        ),
        trace_id=TRACE_ID,
    )


def not_run_output() -> TestOutput:
    """A test with a simulation refused before anything was sent."""
    return TestOutput(
        stop_reason=StopReason.ERROR,
        error=RunError(
            kind=ErrorKind.NOT_RUN,
            message="The test was not run because it could not be scored. The goal is unclear.",
        ),
    )


OUTPUTS = {
    build.__name__: build
    for build in (
        one_message_output,
        script_output,
        given_history_output,
        simulated_output,
        failed_reply_output,
        not_run_output,
    )
}


def dumped_outputs() -> Dict[str, dict]:
    """Every output example as ``test_result.test_output`` holds it."""
    return {name: build().dumped() for name, build in OUTPUTS.items()}
