"""spec_of_test: the test as it ran, stored on each result."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from rhesis.backend.app.services.result_spec import spec_of_test


def _test(config=None, metadata=None, prompt=None):
    return SimpleNamespace(
        id=uuid4(), test_configuration=config, test_metadata=metadata, prompt=prompt
    )


@pytest.mark.unit
class TestSpecOfTest:
    def test_a_scripted_test_is_its_prompt_as_one_turn(self):
        prompt = SimpleNamespace(content="Hi", expected_response="Hello")
        config = {"expected_tool_calls": [{"name": "lookup"}]}

        spec = spec_of_test(_test(config, prompt=prompt), simulated=False)

        assert spec["turns"] == [
            {
                "input": "Hi",
                "files": [],
                "expect": {"response": "Hello", "tool_calls": [{"name": "lookup"}]},
            }
        ]

    def test_a_simulation_keeps_its_goal_and_contract(self):
        config = {"goal": "Book a flight", "max_turns": 4, "scenario": "Busy traveller"}
        contract = {"pass_when": "a booking is confirmed"}

        spec = spec_of_test(
            _test(config, metadata={"evaluation_contract": contract}), simulated=True
        )

        assert spec["simulation"] == {"scenario": "Busy traveller", "max_turns": 4}
        assert spec["expect"]["goal"] == "Book a flight"
        assert spec["expect"]["contract"] == contract

    def test_a_simulation_without_a_goal_stores_none(self):
        assert spec_of_test(_test({"max_turns": 4}), simulated=True) is None
