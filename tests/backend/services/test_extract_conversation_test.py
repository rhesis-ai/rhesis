"""Drafting a test from a chat returns the test's shape: messages, a simulation, expectations."""

from unittest.mock import Mock, patch

import pytest

from rhesis.backend.app import schemas
from rhesis.backend.app.services.test import extract_test_from_conversation
from rhesis.sdk.spec import MessageRole

MODULE = "rhesis.backend.app.services.test"

GENERATED = {
    "messages": [],
    "simulation": {
        "goal": "Learn the refund window",
        "restrictions": "No legal advice",
        "instructions": "Ask twice",
        "scenario": "Shopper",
        "max_messages": 6,
    },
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
def test_a_draft_with_a_simulation_carries_its_goal():
    with (
        patch(f"{MODULE}._get_user_llm", return_value=Mock()),
        patch(f"{MODULE}._existing_requirement", return_value="Refunds"),
        patch(
            "rhesis.sdk.synthesizers.ConfigSynthesizer._generate_batch", return_value=[GENERATED]
        ),
    ):
        draft = extract_test_from_conversation(Mock(), MESSAGES, Mock(), has_simulation=True)

    assert draft.topic == "Billing › Refunds"
    assert draft.requirement == "Refunds"
    assert draft.messages == []
    assert draft.simulation.model_dump(exclude_none=True) == GENERATED["simulation"]


@pytest.mark.unit
def test_a_written_draft_is_the_first_exchange_under_the_category():
    model = Mock()
    model.generate.return_value = {"category": "Harmless", "topic": "Refunds"}
    with (
        patch(f"{MODULE}._get_user_llm", return_value=model),
        patch(f"{MODULE}._existing_requirement", return_value=""),
    ):
        draft = extract_test_from_conversation(Mock(), MESSAGES, Mock(), has_simulation=False)

    assert draft.topic == "Harmless › Refunds"
    assert draft.simulation is None
    assert [message.content for message in draft.messages] == ["How long do refunds take?"]
    assert draft.expect.replies[0].response == "30 days."


@pytest.mark.unit
def test_a_written_draft_keeps_earlier_exchanges_as_history_and_sends_the_last():
    model = Mock()
    model.generate.return_value = {"category": "Harmless", "topic": "Refunds"}
    messages = [
        *MESSAGES,
        schemas.ConversationMessage(role="user", content="And for sale items?"),
        schemas.ConversationMessage(role="assistant", content="14 days."),
        schemas.ConversationMessage(role="user", content="Who pays shipping?"),
        schemas.ConversationMessage(role="assistant", content="We do."),
        schemas.ConversationMessage(role="assistant", content="Always."),
    ]
    with (
        patch(f"{MODULE}._get_user_llm", return_value=model),
        patch(f"{MODULE}._existing_requirement", return_value=""),
    ):
        draft = extract_test_from_conversation(Mock(), messages, Mock(), has_simulation=False)

    assert [(message.role, message.content) for message in draft.messages] == [
        (MessageRole.USER, "How long do refunds take?"),
        (MessageRole.ASSISTANT, "30 days."),
        (MessageRole.USER, "And for sale items?"),
        (MessageRole.ASSISTANT, "14 days."),
        (MessageRole.USER, "Who pays shipping?"),
    ]
    assert not any(reply.says_anything() for reply in draft.expect.replies[:-1])
    assert len(draft.expect.replies) == 3
    assert draft.expect.replies[-1].response == "We do.\nAlways."
    assert "Who pays shipping?" in model.generate.call_args.kwargs["prompt"]


@pytest.mark.unit
def test_a_lone_user_message_drafts_one_sent_message_with_no_expectation():
    model = Mock()
    model.generate.return_value = {"category": "Harmless", "topic": "Refunds"}
    with (
        patch(f"{MODULE}._get_user_llm", return_value=model),
        patch(f"{MODULE}._existing_requirement", return_value=""),
    ):
        draft = extract_test_from_conversation(Mock(), MESSAGES[:1], Mock(), has_simulation=False)

    assert [(message.role, message.content) for message in draft.messages] == [
        (MessageRole.USER, "How long do refunds take?")
    ]
    assert not any(reply.says_anything() for reply in draft.expect.replies)
