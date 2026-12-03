"""result_spec_of: the test as it runs, stored on each of its results."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from rhesis.backend.jobs.execution.executors.results import result_spec_of


def _test(**columns):
    values = {
        "id": uuid4(),
        "turns": [],
        "simulate": False,
        "goal": None,
        "restrictions": None,
        "instructions": None,
        "scenario": None,
        "min_turns": None,
        "max_turns": None,
        "expect_data": {},
        "metrics": [],
    }
    return SimpleNamespace(**{**values, **columns})


@pytest.mark.unit
class TestResultSpecOf:
    def test_a_scripted_test_keeps_its_turns_and_expectations(self):
        test = _test(
            turns=[{"input": "Hi", "expect": {"response": "Hello"}}],
            expect_data={"contract": {"criteria": ["polite"]}},
        )

        spec = result_spec_of(test)

        assert spec["turns"][0]["input"] == "Hi"
        assert spec["turns"][0]["expect"] == {"response": "Hello"}
        assert spec["expect"]["contract"] == {"criteria": ["polite"]}
        assert "simulation" not in spec

    def test_a_simulated_test_keeps_its_goal_and_simulation(self):
        spec = result_spec_of(_test(simulate=True, goal="Book a flight", max_turns=4))

        assert spec["expect"]["goal"] == "Book a flight"
        assert spec["simulation"]["max_turns"] == 4

    def test_a_simulation_without_a_goal_stores_none(self):
        assert result_spec_of(_test(simulate=True, max_turns=4)) is None
