"""result_spec_of: the test as it runs, stored on each of its results."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from rhesis.backend.jobs.execution.executors.results import result_spec_of


def _test(**columns):
    values = {
        "id": uuid4(),
        "messages": [],
        "simulate": False,
        "goal": None,
        "restrictions": None,
        "instructions": None,
        "scenario": None,
        "min_messages": None,
        "max_messages": None,
        "contract": None,
        "expect_data": {},
        "metrics": [],
    }
    return SimpleNamespace(**{**values, **columns})


@pytest.mark.unit
class TestResultSpecOf:
    def test_a_test_keeps_its_messages_and_expectations(self):
        test = _test(
            messages=[{"role": "user", "content": "Hi"}],
            expect_data={"replies": [{"response": "Hello"}]},
        )

        spec = result_spec_of(test)

        assert [(m["role"], m["content"]) for m in spec["messages"]] == [("user", "Hi")]
        assert spec["expect"]["replies"] == [{"response": "Hello"}]
        assert "simulation" not in spec

    def test_a_simulated_test_keeps_its_simulation(self):
        contract = {"criteria": ["polite"]}
        spec = result_spec_of(
            _test(simulate=True, goal="Book a flight", max_messages=4, contract=contract)
        )

        assert spec["simulation"]["goal"] == "Book a flight"
        assert spec["simulation"]["contract"] == contract
        assert spec["simulation"]["max_messages"] == 4

    def test_a_simulation_without_a_goal_stores_none(self):
        assert result_spec_of(_test(simulate=True, max_messages=4)) is None
