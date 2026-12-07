"""Drafting a conversation test from a chat reads the synthesizer's new-shape output."""

from unittest.mock import Mock, patch

from rhesis.backend.app import schemas
from rhesis.backend.app.services.test import _extract_multi_turn_test

GENERATED = {
    "turns": [],
    "simulation": {"instructions": "Ask twice", "scenario": "Shopper", "max_turns": 6},
    "expect": {"goal": "Learn the refund window", "restrictions": "No legal advice"},
    "metrics": [],
    "requirement": None,
    "topic": "Billing › Refunds",
    "metadata": {"generated_by": "ConfigSynthesizer"},
}


def test_the_draft_carries_the_goal_and_simulation():
    messages = [
        schemas.ConversationMessage(role="user", content="How long do refunds take?"),
        schemas.ConversationMessage(role="assistant", content="30 days."),
    ]
    module = "rhesis.backend.app.services.test"
    with (
        patch(f"{module}._get_user_llm", return_value=Mock()),
        patch(f"{module}._existing_requirement", return_value="Refunds"),
        patch(
            "rhesis.sdk.synthesizers.ConfigSynthesizer._generate_batch", return_value=[GENERATED]
        ),
    ):
        draft = _extract_multi_turn_test(Mock(), messages, Mock())

    assert draft.topic == "Billing › Refunds"
    assert draft.requirement == "Refunds"
    assert draft.test_configuration == {
        "instructions": "Ask twice",
        "scenario": "Shopper",
        "max_turns": 6,
        "goal": "Learn the refund window",
        "restrictions": "No legal advice",
    }
