"""The SDK Test on the test's own shape: turns, an optional simulation, expectations, metrics."""

import os
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from rhesis.sdk.entities.test import Test
from rhesis.sdk.enums import TestOrigin
from rhesis.sdk.spec import Expect, Facet, Simulation, TestMetric, Turn

os.environ["RHESIS_BASE_URL"] = "http://test:8000"

METRIC = {"name": "Polite", "class_name": "NumericJudge", "threshold": 0.5}


def test_a_question_shorthand_is_one_written_turn():
    test = Test(input="What is the refund window?", expected_response="30 days")

    assert test.turns == [
        Turn(input="What is the refund window?", expect=Expect(response="30 days"))
    ]
    assert test.simulation is None
    assert test.facet is Facet.SCRIPTED


def test_a_simulation_shorthand_simulates_toward_the_goal():
    test = Test(goal="Get a refund", restrictions="No legal advice", simulate=True, max_turns=6)

    assert test.turns == []
    assert test.simulation == Simulation(max_turns=6)
    assert test.expect == Expect(goal="Get a refund", restrictions="No legal advice")
    assert test.facet is Facet.SIMULATED


def test_simulation_settings_alone_make_a_test_simulate():
    test = Test(goal="Get a refund", instructions="Act as an annoyed customer")

    assert test.simulation == Simulation(instructions="Act as an annoyed customer")


def test_a_goal_without_simulation_is_a_scripted_test_s_expectation():
    test = Test(input="I want a refund", goal="The bot offers a refund")

    assert test.simulation is None
    assert test.expect.goal == "The bot offers a refund"
    assert test.spec.facet is Facet.SCRIPTED


def test_written_turns_can_be_followed_by_a_simulation():
    test = Test(
        turns=[Turn(input="Hi", reply="Hello, how can I help?"), Turn(input="My order is late")],
        simulation=Simulation(instructions="Push for a refund"),
        expect=Expect(goal="Get a refund"),
        metrics=[TestMetric(**METRIC)],
    )

    assert test.spec.sent_turns == [1]
    assert test.metrics[0].name == "Polite"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"input": "q", "turns": [{"input": "other"}]},
        {"goal": "g", "expect": {"goal": "other"}},
        {"instructions": "i", "simulation": {"scenario": "s"}},
        {"simulate": True, "simulation": {"scenario": "s"}},
        {"simulate": False, "max_turns": 3},
        {"expected_response": "a"},
    ],
)
def test_a_shorthand_can_t_contradict_the_shape(kwargs):
    with pytest.raises(ValidationError):
        Test(**kwargs)


def test_the_spec_checks_the_rules_a_saved_test_meets():
    with pytest.raises(ValidationError, match="a simulation needs a goal"):
        _ = Test(simulate=True).spec


def test_a_test_read_from_the_api_keeps_every_turn_and_metric():
    stored = {
        "id": "t-1",
        "topic": {"name": "Billing › Refunds"},
        "requirement": {"name": "Refunds"},
        "turns": [
            {"input": "Hi", "reply": "Hello"},
            {"input": "Refund ORD-1", "expect": {"tool_calls": [{"name": "issue_refund"}]}},
        ],
        "simulation": None,
        "expect": {"goal": "Get a refund"},
        "metrics": [{**METRIC, "id": "6f1c5e0e-8d77-4c8e-9a43-2c6f0f5f1a10"}],
        "test_metadata": {"source": "chat"},
        # Fields older clients read; the new shape ignores them.
        "prompt": {"content": "Hi"},
        "test_type": {"type_value": "Single-Turn"},
        "test_configuration": None,
        "category": "Billing",
    }

    test = Test.model_validate(stored)

    assert test.topic == "Billing › Refunds"
    assert test.requirement == "Refunds"
    assert len(test.turns) == 2 and test.turns[0].is_given
    assert test.turns[1].expect.tool_calls[0].name == "issue_refund"
    assert str(test.metrics[0].id) == "6f1c5e0e-8d77-4c8e-9a43-2c6f0f5f1a10"
    assert test.metadata == {"source": "chat"}
    assert not hasattr(test, "category")


def _pushed(test: Test) -> dict:
    with (
        patch.object(Test, "_create", return_value={"id": "new"}) as create,
        patch.object(Test, "_update", return_value={"id": test.id}) as update,
    ):
        test.push()
    call = create if create.called else update
    return call.call_args.args[-1]


def test_a_new_test_sends_its_whole_shape_and_nothing_old():
    payload = _pushed(
        Test(input="q", expected_response="a", topic="A › B", origin="trace", metadata={"k": 1})
    )

    assert payload["turns"] == [{"input": "q", "files": [], "expect": {"response": "a"}}]
    assert payload["expect"] == {}
    assert payload["metrics"] == []
    assert payload["simulation"] is None
    assert payload["test_metadata"] == {"k": 1}
    assert payload["origin"] == TestOrigin.TRACE.value
    assert not {"prompt", "test_configuration", "test_type", "metadata"} & payload.keys()


def test_an_update_sends_only_what_was_set():
    payload = _pushed(Test(id="t-1", topic="Billing"))

    assert payload == {"topic": "Billing"}


def test_an_update_can_stop_a_test_simulating():
    test = Test(id="t-1")
    test.simulation = None

    assert _pushed(test) == {"simulation": None}


@pytest.mark.parametrize(
    "old, hint",
    [
        ({"prompt": {"content": "q"}}, "input="),
        ({"test_type": "Multi-Turn", "goal": "g"}, "simulation"),
        ({"test_configuration": {"goal": "g"}}, "simulate=True"),
        ({"input": "q", "expected_tool_calls": [{"name": "lookup"}]}, "turn's expect"),
        ({"category": "Safety", "input": "q"}, "topic path"),
    ],
)
def test_old_fields_are_refused_with_what_replaced_them(old, hint):
    with pytest.raises(ValidationError, match=hint):
        Test(**old)


def test_shorthands_are_for_a_new_test():
    with pytest.raises(ValidationError, match="describe a new test"):
        Test(id="t-1", restrictions="No legal advice")


def test_a_metric_the_caller_gave_no_id_is_sent_without_one():
    stored = TestMetric(id="6f1c5e0e-8d77-4c8e-9a43-2c6f0f5f1a10", **METRIC)
    test = Test(id="t-1")
    test.metrics = [stored, TestMetric(name="Brief", class_name="NumericJudge")]

    sent = _pushed(test)["metrics"]

    assert sent[0]["id"] == "6f1c5e0e-8d77-4c8e-9a43-2c6f0f5f1a10"
    assert "id" not in sent[1]
