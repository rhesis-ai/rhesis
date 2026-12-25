"""The SDK Test on the test's own shape: messages, an optional simulation, expectations,
metrics."""

import os
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from rhesis.sdk.entities.test import Test
from rhesis.sdk.enums import TestOrigin
from rhesis.sdk.spec import Expect, Message, MessageRole, ReplyExpect, Simulation, TestMetric

os.environ["RHESIS_BASE_URL"] = "http://test:8000"

METRIC = {"name": "Polite", "class_name": "NumericJudge", "threshold": 0.5}


def user(content: str) -> Message:
    return Message(role=MessageRole.USER, content=content)


def assistant(content: str) -> Message:
    return Message(role=MessageRole.ASSISTANT, content=content)


def test_a_question_shorthand_is_one_message_and_its_expected_reply():
    test = Test(input="What is the refund window?", expected_response="30 days")

    assert test.messages == [user("What is the refund window?")]
    assert test.expect == Expect(replies=[ReplyExpect(response="30 days")])
    assert test.simulation is None
    assert not test.has_simulation


def test_a_question_without_an_expected_response_expects_nothing():
    test = Test(input="Hi")

    assert test.expect == Expect()


def test_a_simulation_shorthand_simulates_toward_the_goal():
    test = Test(goal="Get a refund", restrictions="No legal advice", max_messages=6)

    assert test.messages == []
    assert test.simulation == Simulation(
        goal="Get a refund", restrictions="No legal advice", max_messages=6
    )
    assert test.expect == Expect()
    assert test.has_simulation


def test_simulate_true_alone_makes_a_test_simulate():
    test = Test(input="Hi", simulate=True)

    assert test.simulation == Simulation()
    assert test.messages == [user("Hi")]


def test_written_messages_can_be_followed_by_a_simulation():
    test = Test(
        messages=[user("Hi"), assistant("Hello, how can I help?"), user("My order is late")],
        simulation=Simulation(goal="Get a refund", instructions="Push for a refund"),
        metrics=[TestMetric(**METRIC)],
    )

    assert test.spec.sent_places == [1]
    assert test.metrics[0].name == "Polite"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"input": "q", "messages": [{"role": "user", "content": "other"}]},
        {"goal": "g", "simulation": {"goal": "other"}},
        {"instructions": "i", "simulation": {"scenario": "s"}},
        {"simulate": True, "simulation": {"scenario": "s"}},
        {"simulate": False, "max_messages": 3},
        {"simulate": False, "goal": "g"},
        {"expected_response": "a"},
        {"input": "q", "expected_response": "a", "expect": {"replies": [{"response": "b"}]}},
    ],
)
def test_a_shorthand_can_t_contradict_the_shape(kwargs):
    with pytest.raises(ValidationError):
        Test(**kwargs)


def test_the_spec_checks_the_rules_a_saved_test_meets():
    with pytest.raises(ValidationError, match="a simulation needs a goal"):
        _ = Test(simulate=True).spec
    with pytest.raises(ValidationError, match="the last message is the user's"):
        _ = Test(messages=[user("Hi"), assistant("Hello")]).spec


def test_a_test_read_from_the_api_keeps_every_message_and_metric():
    stored = {
        "id": "t-1",
        "topic": {"name": "Billing › Refunds"},
        "requirement": {"name": "Refunds"},
        "messages": [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": "Refund ORD-1"},
        ],
        "simulation": None,
        "expect": {"replies": [{}, {"tool_calls": [{"name": "issue_refund"}]}]},
        "metrics": [{**METRIC, "id": "6f1c5e0e-8d77-4c8e-9a43-2c6f0f5f1a10"}],
        "test_metadata": {"source": "chat"},
    }

    test = Test.model_validate(stored)

    assert test.topic == "Billing › Refunds"
    assert test.requirement == "Refunds"
    assert len(test.messages) == 3 and test.spec.history_places == [0]
    assert test.expect.reply(1).tool_calls[0].name == "issue_refund"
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

    assert payload["messages"] == [{"role": "user", "content": "q", "files": []}]
    assert payload["expect"] == {"replies": [{"response": "a"}]}
    assert payload["metrics"] == []
    assert payload["simulation"] is None
    assert payload["test_metadata"] == {"k": 1}
    assert payload["origin"] == TestOrigin.TRACE.value
    assert not {"prompt", "turns", "test_configuration", "test_type", "metadata"} & payload.keys()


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
        ({"turns": [{"input": "q"}]}, "now messages="),
        ({"goal": "g", "max_turns": 3}, "renamed max_messages"),
        ({"goal": "g", "min_turns": 3}, "renamed min_messages"),
        ({"test_type": "Multi-Turn", "goal": "g"}, "simulation"),
        ({"test_configuration": {"goal": "g"}}, "simulate=True"),
        ({"input": "q", "expected_tool_calls": [{"name": "lookup"}]}, "expect.replies"),
        ({"category": "Safety", "input": "q"}, "topic path"),
        # Old fields beside the new shape are refused too, not silently dropped
        ({"input": "q", "prompt": {"content": "q"}}, "input="),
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
