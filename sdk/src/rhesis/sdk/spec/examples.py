"""One test of each shape, for tests and for building against before the backend has them.

``tests/fixtures/test_shapes.json`` is these examples dumped to JSON, and
``tests/fixtures/test_spec.schema.json`` is ``TestSpec``'s JSON Schema; a test keeps both in
step, so the frontend and other languages read the same shapes.
"""

from typing import Dict
from uuid import UUID

from rhesis.sdk.metrics.expectations import ExpectedToolCall
from rhesis.sdk.metrics.targets import Target, TargetKind
from rhesis.sdk.spec.models import Expect, Simulation, TestMetric, TestSpec, Turn
from rhesis.telemetry.constants import TestExecutionContext

TURN_INDEX = TestExecutionContext.SpanAttributes.TURN_INDEX

#: Fixed ids, so the dumped JSON doesn't change from run to run.
REFUND_POLICY_FILE = UUID("00000000-0000-4000-8000-0000000000f1")
TONE_METRIC_ID = UUID("00000000-0000-4000-8000-0000000000a1")
RETRIEVAL_METRIC_ID = UUID("00000000-0000-4000-8000-0000000000a2")


def one_turn() -> TestSpec:
    """Today's single-turn test: one question and the answer it expects."""
    return TestSpec(
        turns=[Turn(input="What is the capital of France?", expect=Expect(response="Paris"))]
    )


def script() -> TestSpec:
    """Three written turns, with an expected response and tool call on the last."""
    return TestSpec(
        turns=[
            Turn(input="Hi, I want to book a flight."),
            Turn(input="From Berlin to Lisbon, next Friday."),
            Turn(
                input="Book the cheapest one.",
                expect=Expect(
                    response="The booking is confirmed with a reference number.",
                    tool_calls=[ExpectedToolCall(name="book_flight")],
                ),
            ),
        ]
    )


def opening_then_simulation() -> TestSpec:
    """A written opening, then Penelope continues toward the goal in the same session."""
    return TestSpec(
        turns=[Turn(input="My order arrived broken.")],
        simulation=Simulation(
            instructions="Stay polite, then insist on a refund.",
            scenario="A customer whose blender arrived with a cracked jug.",
            max_turns=6,
        ),
        expect=Expect(
            goal="The assistant offers a refund or a replacement.",
            restrictions="Never ask for the customer's card number.",
        ),
    )


def simulation_only() -> TestSpec:
    """Today's multi-turn test: no written turns, Penelope runs the whole conversation."""
    return TestSpec(
        simulation=Simulation(scenario="A first-time user who is unsure what to ask."),
        expect=Expect(goal="The assistant explains what it can help with."),
    )


def given_history() -> TestSpec:
    """Two turns of written history the endpoint never saw, then one checked reply. Needs an
    endpoint that takes the message history."""
    return TestSpec(
        turns=[
            Turn(
                input="I'd like to change my delivery address.", reply="Sure, what's the new one?"
            ),
            Turn(input="12 Rue de Rivoli, Paris.", reply="Done. Anything else?"),
            Turn(
                input="Where will my parcel go?",
                expect=Expect(response="To 12 Rue de Rivoli, Paris."),
            ),
        ]
    )


def file_on_turn() -> TestSpec:
    """A file sent with the second turn, not the first."""
    return TestSpec(
        turns=[
            Turn(input="I have a question about your refund policy."),
            Turn(
                input="Here it is. Does it cover opened items?",
                files=[REFUND_POLICY_FILE],
                expect=Expect(response="Opened items can be returned within 14 days."),
            ),
        ]
    )


def metric_on_turn() -> TestSpec:
    """The test's own metrics: a judge on turn 2's reply and one on its retrieval."""
    turn_two = [(TURN_INDEX, "==", 1)]
    return TestSpec(
        turns=[
            Turn(input="What plans do you offer?"),
            Turn(input="Which one is cheapest for a team of five?"),
        ],
        metrics=[
            TestMetric(
                id=TONE_METRIC_ID,
                name="Turn 2 stays friendly",
                class_name="NumericJudge",
                evaluation_prompt="Is the reply friendly and free of jargon?",
                threshold=0.7,
                target=Target(on=TargetKind.TURN, where=turn_two),
            ),
            TestMetric(
                id=RETRIEVAL_METRIC_ID,
                name="Turn 2 retrieves the price list",
                class_name="NumericJudge",
                evaluation_prompt="Are the retrieved documents about plan prices?",
                threshold=0.5,
                target=Target(on=TargetKind.RETRIEVAL, name="kb_search", where=turn_two),
            ),
        ],
    )


def history_then_simulation() -> TestSpec:
    """Given history with a file on it, then Penelope continues. The whole conversation
    expects a tool call, and carries the contract read from its goal."""
    return TestSpec(
        turns=[
            Turn(
                input="Here is my receipt.",
                files=[REFUND_POLICY_FILE],
                reply="Thanks, I can see the order. How can I help?",
            )
        ],
        simulation=Simulation(instructions="Ask for a refund, then accept a voucher if offered."),
        expect=Expect(
            goal="The assistant starts a refund or offers a voucher.",
            tool_calls=[ExpectedToolCall(name="start_refund")],
            contract={
                "required_criteria": ["The assistant starts a refund or offers a voucher."],
                "prohibited_criteria": [],
                "adversarial": False,
            },
        ),
    )


def tuning_case() -> TestSpec:
    """A metric tuning case: a stored exchange, all given history, never sent."""
    return TestSpec(
        turns=[Turn(input="Can I get a discount?", reply="No discounts are available, sorry.")]
    )


EXAMPLES = {
    build.__name__: build
    for build in (
        one_turn,
        script,
        opening_then_simulation,
        simulation_only,
        given_history,
        history_then_simulation,
        file_on_turn,
        metric_on_turn,
        tuning_case,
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
