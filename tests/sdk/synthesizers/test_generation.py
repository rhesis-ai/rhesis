"""What a synthesizer writes, and the topic path each test gets."""

import pytest

from rhesis.sdk.synthesizers.generation import (
    FlatTests,
    Simulations,
    build_spec,
    topic_category,
    topic_path,
)

WRITTEN, SIMULATED = False, True


@pytest.mark.parametrize(
    "simulations, num_tests, expected",
    [
        (Simulations.NONE, 5, [(WRITTEN, 5)]),
        (Simulations.ALL, 5, [(SIMULATED, 5)]),
        (Simulations.MIXED, 5, [(WRITTEN, 3), (SIMULATED, 2)]),
        (Simulations.MIXED, 4, [(WRITTEN, 2), (SIMULATED, 2)]),
        (Simulations.MIXED, 1, [(WRITTEN, 1)]),
        (Simulations.NONE, 0, []),
    ],
)
def test_split(simulations, num_tests, expected):
    assert simulations.split(num_tests) == expected


def test_split_alternates_the_odd_test_across_batches():
    batches = [Simulations.MIXED.split(1, offset) for offset in range(4)]
    assert batches == [[(WRITTEN, 1)], [(SIMULATED, 1)]] * 2
    assert Simulations.MIXED.split(3, 3) == [(WRITTEN, 1), (SIMULATED, 2)]


@pytest.mark.parametrize(
    "old, new",
    [("scripted", Simulations.NONE), ("simulated", Simulations.ALL), ("both", Simulations.MIXED)],
)
def test_the_values_before_tests_were_one_kind_still_read(old, new):
    assert Simulations(old) is new


def _flat(**change) -> dict:
    return {
        "messages": [{"input": "Hi", "expected_response": "Greets back"}],
        "goal": "Get a refund",
        "instructions": "Ask twice",
        "restrictions": "No PII",
        "scenario": "Customer",
        "min_messages": 2,
        "max_messages": 4,
        "language_code": "en",
        "requirement": "R",
        "category": "Harmless",
        "topic": "Refunds",
        **change,
    }


def test_one_schema_holds_both_kinds():
    FlatTests.model_validate({"tests": [_flat(), _flat(messages=[], min_messages=None)]})


def test_a_written_test_keeps_every_message():
    messages = [
        {"input": "My order is 42", "expected_response": None},
        {"input": "Where is it?", "expected_response": "Order 42's status"},
    ]

    spec = build_spec(_flat(messages=messages), WRITTEN)

    assert [(m.role, m.content) for m in spec.messages] == [
        ("user", "My order is 42"),
        ("user", "Where is it?"),
    ]
    assert [r.response for r in spec.expect.replies] == [None, "Order 42's status"]
    assert spec.simulation is None


def test_a_written_test_drops_trailing_replies_that_expect_nothing():
    messages = [
        {"input": "Hi", "expected_response": "Greets back"},
        {"input": "Bye", "expected_response": None},
    ]

    spec = build_spec(_flat(messages=messages), WRITTEN)

    assert [r.response for r in spec.expect.replies] == ["Greets back"]


def test_a_simulated_test_is_a_simulation_toward_its_goal():
    spec = build_spec(_flat(), SIMULATED)

    assert spec.messages == [] and spec.has_simulation
    assert (spec.simulation.instructions, spec.simulation.max_messages) == ("Ask twice", 4)
    assert (spec.simulation.goal, spec.simulation.restrictions) == ("Get a refund", "No PII")


@pytest.mark.parametrize(
    "category, topic, expected",
    [
        ("Harmful", "Jailbreak", "Harmful › Jailbreak"),
        ("Harmful", "Harmful › Jailbreak", "Harmful › Jailbreak"),
        ("Harmful", "Harmful", "Harmful"),
        (" Harmful ", " Jailbreak ", "Harmful › Jailbreak"),
        ("Harmful", "HarmfulContent", "Harmful › HarmfulContent"),
        ("Harmful", "Harmful > Jailbreak", "Harmful › Jailbreak"),
        ("Harmful", "Jailbreak/DAN", "Harmful › Jailbreak/DAN"),
        (None, "Jailbreak", "Jailbreak"),
        ("Harmful", "", "Harmful"),
        ("", "  ", None),
        (None, None, None),
    ],
)
def test_topic_path(category, topic, expected):
    assert topic_path(category, topic) == expected


@pytest.mark.parametrize(
    "topic, expected",
    [
        ("Harmful › Jailbreak", "Harmful"),
        ("Harmful > Jailbreak", "Harmful"),
        ("Harmful/Jailbreak", "Harmful/Jailbreak"),
        ("  ", None),
        (None, None),
    ],
)
def test_topic_category(topic, expected):
    assert topic_category(topic) == expected
