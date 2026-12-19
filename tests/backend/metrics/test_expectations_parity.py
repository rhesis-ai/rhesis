"""The backend reads a test's expectations from its columns as the SDK reads them from its
spec, so a test is judged the same wherever it is evaluated."""

from types import SimpleNamespace

import pytest

from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.metrics.applicability import stated_expectations
from rhesis.sdk.spec import Expect, Simulation, TestSpec, Turn
from rhesis.sdk.spec.examples import EXAMPLES

CALL = {"name": "book_flight"}
EXTRA = {
    "scripted_calls_per_turn": lambda: TestSpec(
        turns=[
            Turn(input="Find flights", expect=Expect(tool_calls=[{"name": "search"}])),
            Turn(input="Book it", expect=Expect(tool_calls=[CALL])),
        ]
    ),
    "opening_with_calls_then_simulation": lambda: TestSpec(
        turns=[Turn(input="Find flights", expect=Expect(tool_calls=[CALL]))],
        simulation=Simulation(instructions="Ask to book"),
        expect=Expect(goal="Booked", contract={"required_criteria": ["Booked"]}),
    ),
    "given_then_calls": lambda: TestSpec(
        turns=[
            Turn(input="Hi", reply="Hello, how can I help?"),
            Turn(input="Book it", expect=Expect(response="Booked", tool_calls=[CALL])),
        ]
    ),
}


@pytest.mark.unit
@pytest.mark.parametrize("name", [*EXAMPLES, *EXTRA])
def test_the_columns_read_as_the_spec(name):
    spec = (EXAMPLES.get(name) or EXTRA[name])()
    test = SimpleNamespace(**spec_columns(spec))

    assert stated_expectations(test, spec.expect.contract) == spec.expectations()
