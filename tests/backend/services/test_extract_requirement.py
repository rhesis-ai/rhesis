"""Save-as-test suggests only a requirement the project already has."""

import uuid
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.services.test import _existing_requirement


def _model(answer):
    model = MagicMock()
    model.generate.return_value = {"requirement": answer}
    return model


@pytest.fixture
def refunds(test_db: Session, test_org_id: str, authenticated_user_id: str) -> str:
    name = f"Refunds {uuid.uuid4().hex[:6]}"
    test_db.add(
        models.Requirement(name=name, organization_id=test_org_id, user_id=authenticated_user_id)
    )
    test_db.flush()
    return name


@pytest.mark.unit
class TestExistingRequirement:
    def test_picks_an_existing_requirement(self, test_db, refunds):
        model = _model(refunds)
        assert _existing_requirement(test_db, model, "USER: refund me") == refunds
        assert refunds in model.generate.call_args.kwargs["prompt"]

    def test_keeps_the_stored_spelling(self, test_db, refunds):
        assert _existing_requirement(test_db, _model(refunds.upper()), "USER: hi") == refunds

    def test_a_name_the_project_lacks_gives_none(self, test_db, refunds):
        assert _existing_requirement(test_db, _model("Invented requirement"), "USER: hi") == ""

    def test_no_pick_gives_none(self, test_db, refunds):
        assert _existing_requirement(test_db, _model(None), "USER: hi") == ""

    def test_no_requirements_means_no_model_call(self):
        db = MagicMock()
        db.query.return_value.filter.return_value.order_by.return_value.limit.return_value = []
        model = _model("Anything")
        assert _existing_requirement(db, model, "USER: hi") == ""
        model.generate.assert_not_called()
