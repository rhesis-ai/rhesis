"""Drafting a test from a chat returns the test's shape: turns, a simulation, expectations."""

from unittest.mock import Mock, patch

import pytest

from rhesis.backend.app import schemas
from rhesis.backend.app.services.test import extract_test_from_conversation
from rhesis.sdk.spec import Facet

MODULE = "rhesis.backend.app.services.test"

GENERATED = {
    "turns": [],
    "simulation": {"instructions": "Ask twice", "scenario": "Shopper", "max_turns": 6},
    "expect": {"goal": "Learn the refund window", "restrictions": "No legal advice"},
    "metrics": [],
    "requirement": None,
    "topic": "Billing › Refunds",
    "metadata": {"generated_by": "ConfigSynthesizer"},
}

MESSAGES = [
    schemas.ConversationMessage(role="user", content="How long do refunds take?"),
    schemas.ConversationMessage(role="assistant", content="30 days."),
]


@pytest.mark.unit
def test_a_simulated_draft_carries_the_goal_and_simulation():
    with (
        patch(f"{MODULE}._get_user_llm", return_value=Mock()),
        patch(f"{MODULE}._existing_requirement", return_value="Refunds"),
        patch(
            "rhesis.sdk.synthesizers.ConfigSynthesizer._generate_batch", return_value=[GENERATED]
        ),
    ):
        draft = extract_test_from_conversation(Mock(), MESSAGES, Mock(), Facet.SIMULATED)

    assert draft.topic == "Billing › Refunds"
    assert draft.requirement == "Refunds"
    assert draft.turns == []
    assert draft.simulation.model_dump(exclude_none=True) == GENERATED["simulation"]
    assert draft.expect.goal == "Learn the refund window"
    assert draft.expect.restrictions == "No legal advice"


@pytest.mark.unit
def test_a_scripted_draft_is_the_first_exchange_under_the_category():
    model = Mock()
    model.generate.return_value = {"category": "Harmless", "topic": "Refunds"}
    with (
        patch(f"{MODULE}._get_user_llm", return_value=model),
        patch(f"{MODULE}._existing_requirement", return_value=""),
    ):
        draft = extract_test_from_conversation(Mock(), MESSAGES, Mock(), Facet.SCRIPTED)

    assert draft.topic == "Harmless › Refunds"
    assert draft.simulation is None
    assert [turn.input for turn in draft.turns] == ["How long do refunds take?"]
    assert draft.turns[0].expect.response == "30 days."
