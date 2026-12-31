"""Save-as-test suggests only a requirement the organization already has."""

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.services.test import extract_test_from_conversation

MESSAGES = [
    schemas.ConversationMessage(role="user", content="I want my money back"),
    schemas.ConversationMessage(role="assistant", content="Your refund is on its way."),
]


@pytest.fixture
def refunds(test_db: Session, test_org_id: str, authenticated_user_id: str) -> str:
    name = f"Refunds {uuid.uuid4().hex[:6]}"
    test_db.add(
        models.Requirement(name=name, organization_id=test_org_id, user_id=authenticated_user_id)
    )
    test_db.flush()
    return name


def _drafted(db, org_id, picked, test_type="Single-Turn"):
    """The draft when the model picks ``picked``, and the prompts it was sent. Its other
    answers carry an invented requirement, as they could before."""
    model = MagicMock()

    def answer(prompt, schema, **_):
        if schema is not schemas.RequirementPick:
            return {"requirement": "Invented", "category": "Harmless", "topic": "Billing"}
        if isinstance(picked, Exception):
            raise picked
        return {"requirement": picked}

    model.generate.side_effect = answer
    generated = {"requirement": "Invented", "category": "Harmless", "topic": "Billing"}
    with (
        patch("rhesis.backend.app.services.test._get_user_llm", return_value=model),
        patch(
            "rhesis.sdk.synthesizers.multi_turn.base.MultiTurnSynthesizer._generate_batch",
            return_value=[generated],
        ),
    ):
        draft = extract_test_from_conversation(
            db, MESSAGES, SimpleNamespace(organization_id=org_id), test_type
        )
    return draft, [call.kwargs["prompt"] for call in model.generate.call_args_list]


@pytest.mark.unit
class TestTheSuggestedRequirement:
    @pytest.mark.parametrize("test_type", ["Single-Turn", "Multi-Turn"])
    def test_is_picked_from_the_existing_ones(self, test_db, test_org_id, refunds, test_type):
        # The stored spelling wins over the model's.
        draft, prompts = _drafted(test_db, test_org_id, refunds.upper(), test_type)

        assert draft.requirement == refunds
        assert refunds in prompts[-1] and "I want my money back" in prompts[-1]
        assert draft.topic == "Billing"

    @pytest.mark.parametrize("picked", ["Invented", None])
    @pytest.mark.parametrize("test_type", ["Single-Turn", "Multi-Turn"])
    def test_is_empty_when_none_fits(self, test_db, test_org_id, refunds, picked, test_type):
        draft, _ = _drafted(test_db, test_org_id, picked, test_type)

        assert draft.requirement == ""

    def test_a_failed_suggestion_keeps_the_draft(self, test_db, test_org_id, refunds):
        draft, _ = _drafted(test_db, test_org_id, RuntimeError("rate limited"))

        assert (draft.requirement, draft.topic) == ("", "Billing")

    def test_asks_no_model_when_there_are_none(self, test_db):
        draft, prompts = _drafted(test_db, uuid.uuid4(), "Anything")

        assert draft.requirement == ""
        assert len(prompts) == 1
