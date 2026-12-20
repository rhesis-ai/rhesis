"""What a synthesizer writes, and the topic path each test gets."""

import pytest

from rhesis.sdk.spec.models import Facet
from rhesis.sdk.synthesizers.generation import (
    FlatTests,
    GenerationFacet,
    build_spec,
    topic_category,
    topic_path,
)

SCRIPTED, SIMULATED = Facet.SCRIPTED, Facet.SIMULATED


@pytest.mark.parametrize(
    "facet, num_tests, expected",
    [
        (GenerationFacet.SCRIPTED, 5, [(SCRIPTED, 5)]),
        (GenerationFacet.SIMULATED, 5, [(SIMULATED, 5)]),
        (GenerationFacet.BOTH, 5, [(SCRIPTED, 3), (SIMULATED, 2)]),
        (GenerationFacet.BOTH, 4, [(SCRIPTED, 2), (SIMULATED, 2)]),
        (GenerationFacet.BOTH, 1, [(SCRIPTED, 1)]),
        (GenerationFacet.SCRIPTED, 0, []),
    ],
)
def test_split(facet, num_tests, expected):
    assert facet.split(num_tests) == expected


def test_split_alternates_the_odd_test_across_batches():
    batches = [GenerationFacet.BOTH.split(1, offset) for offset in range(4)]
    assert batches == [[(SCRIPTED, 1)], [(SIMULATED, 1)]] * 2
    assert GenerationFacet.BOTH.split(3, 3) == [(SCRIPTED, 1), (SIMULATED, 2)]


def test_the_facets_reuse_the_spec_values():
    assert {GenerationFacet.SCRIPTED.value, GenerationFacet.SIMULATED.value} == {
        facet.value for facet in Facet
    }


def _flat(**change) -> dict:
    return {
        "turns": [{"input": "Hi", "expected_response": "Greets back"}],
        "goal": "Get a refund",
        "instructions": "Ask twice",
        "restrictions": "No PII",
        "scenario": "Customer",
        "min_turns": 2,
        "max_turns": 4,
        "language_code": "en",
        "requirement": "R",
        "category": "Harmless",
        "topic": "Refunds",
        **change,
    }


def test_one_schema_holds_both_facets():
    FlatTests.model_validate({"tests": [_flat(), _flat(turns=[], min_turns=None)]})


def test_a_scripted_test_keeps_every_written_turn():
    turns = [
        {"input": "My order is 42", "expected_response": None},
        {"input": "Where is it?", "expected_response": "Order 42's status"},
    ]

    spec = build_spec(_flat(turns=turns), SCRIPTED)

    assert [(t.input, t.expect.response) for t in spec.turns] == [
        ("My order is 42", None),
        ("Where is it?", "Order 42's status"),
    ]
    assert spec.simulation is None and spec.expect.goal is None


def test_a_simulated_test_is_a_goal_and_a_simulation():
    spec = build_spec(_flat(), SIMULATED)

    assert spec.turns == []
    assert (spec.simulation.instructions, spec.simulation.max_turns) == ("Ask twice", 4)
    assert (spec.expect.goal, spec.expect.restrictions) == ("Get a refund", "No PII")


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
