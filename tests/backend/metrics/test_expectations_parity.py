"""The backend reads a test's expectations from its columns as the SDK reads them from its
spec, so a test is judged the same wherever it is evaluated."""

from types import SimpleNamespace

import pytest

from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.metrics.applicability import stated_expectations
from rhesis.sdk.spec import Expect, ReplyExpect, Simulation, TestSpec
from rhesis.sdk.spec.examples import EXAMPLES

CALL = {"name": "book_flight"}
EXTRA = {
    "calls_per_reply": lambda: TestSpec(
        messages=[
            {"role": "user", "content": "Find flights"},
            {"role": "user", "content": "Book it"},
        ],
        expect={
            "replies": [
                ReplyExpect(tool_calls=[{"name": "search"}]),
                ReplyExpect(tool_calls=[CALL]),
            ]
        },
    ),
    "opening_with_calls_then_simulation": lambda: TestSpec(
        messages=[{"role": "user", "content": "Find flights"}],
        simulation=Simulation(
            goal="Booked",
            instructions="Ask to book",
            contract={"required_criteria": ["Booked"]},
        ),
        expect=Expect(replies=[ReplyExpect(tool_calls=[CALL])]),
    ),
    "documents": lambda: TestSpec(
        messages=[{"role": "user", "content": "How long does a refund take?"}],
        expect={"replies": [ReplyExpect(retrievals=["Refunds take 5 days."])]},
    ),
    "history_then_calls": lambda: TestSpec(
        messages=[
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello, how can I help?"},
            {"role": "user", "content": "Book it"},
        ],
        expect={"replies": [{}, ReplyExpect(response="Booked", tool_calls=[CALL])]},
    ),
}


@pytest.mark.unit
@pytest.mark.parametrize("name", [*EXAMPLES, *EXTRA])
def test_the_columns_read_as_the_spec(name):
    spec = (EXAMPLES.get(name) or EXTRA[name])()
    test = SimpleNamespace(**spec_columns(spec))

    contract = spec.simulation.contract if spec.simulation else None
    assert stated_expectations(test, contract) == spec.expectations()
