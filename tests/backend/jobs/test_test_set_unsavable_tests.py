"""A generated test that does not fit the test schema is dropped, not the whole set."""

import uuid
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models

MULTI_TURN = {
    "test_configuration": {"goal": "Get a refund", "min_turns": 2, "max_turns": 5},
    "requirement": "Refunds",
    "topic": "Support/Orders",
    "test_type": "Multi-Turn",
}


def _test_set(tests):
    ts = MagicMock()
    ts.name = "Generated Set"
    ts.description = "Auto-generated"
    ts.short_description = "Short"
    ts.metadata = {}
    ts.tests = tests
    return ts


@pytest.mark.unit
class TestUnsavableTestsOnTheAttachPath:
    """The UI pre-creates the test set, so its generations save through this path."""

    def test_when_no_test_fits_it_fails_before_touching_the_set(self):
        from rhesis.backend.jobs.test_set import (
            GeneratedTestsUnsavable,
            _attach_tests_to_existing_test_set,
        )

        bad = {**MULTI_TURN, "test_configuration": {"goal": "   "}}
        task = MagicMock()

        with pytest.raises(GeneratedTestsUnsavable):
            _attach_tests_to_existing_test_set(
                task, _test_set([bad]), test_set_id=str(uuid.uuid4()), org_id="o", user_id="u"
            )
        task.get_db_session.assert_not_called()

    def test_only_the_tests_that_fit_are_attached(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        from rhesis.backend.jobs.test_set import _attach_tests_to_existing_test_set

        test_set = models.TestSet(
            name="Pre-created", organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add(test_set)
        test_db.commit()

        @contextmanager
        def session():
            yield test_db

        task = MagicMock()
        task.get_db_session = session
        bad = {**MULTI_TURN, "test_configuration": {"goal": "x", "min_turns": 9, "max_turns": 2}}

        _attach_tests_to_existing_test_set(
            task,
            _test_set([dict(MULTI_TURN), bad]),
            test_set_id=str(test_set.id),
            org_id=test_org_id,
            user_id=authenticated_user_id,
        )

        test_db.refresh(test_set)
        assert len(test_set.tests) == 1

    def test_when_no_test_fits_the_message_does_not_blame_the_model(self):
        from rhesis.backend.jobs.test_set import (
            GeneratedTestsUnsavable,
            _attach_tests_to_existing_test_set,
        )

        bad = {**MULTI_TURN, "test_configuration": {"goal": "x", "min_turns": 9, "max_turns": 2}}

        with pytest.raises(GeneratedTestsUnsavable, match="None of the 1 generated tests"):
            _attach_tests_to_existing_test_set(
                MagicMock(),
                _test_set([bad]),
                test_set_id=str(uuid.uuid4()),
                org_id="o",
                user_id="u",
            )


@pytest.mark.unit
def test_generated_tests_in_the_new_shape_are_saved_whole(
    test_db: Session, test_org_id: str, authenticated_user_id: str
):
    """The synthesizers hand over SDK tests with turns, a simulation and expectations."""
    from rhesis.backend.jobs.test_set import _attach_tests_to_existing_test_set
    from rhesis.sdk.entities import Test

    test_set = models.TestSet(
        name="Pre-created", organization_id=test_org_id, user_id=authenticated_user_id
    )
    test_db.add(test_set)
    test_db.commit()

    @contextmanager
    def session():
        yield test_db

    task = MagicMock()
    task.get_db_session = session
    generated = [
        Test(
            topic="Support › Orders",
            input="Wo ist meine Bestellung?",
            expected_response="Unterwegs",
            language_code="de",
        ),
        Test(topic="Support › Orders", goal="Get a refund", simulate=True, max_turns=5),
    ]

    _attach_tests_to_existing_test_set(
        task,
        _test_set(generated),
        test_set_id=str(test_set.id),
        org_id=test_org_id,
        user_id=authenticated_user_id,
    )

    test_db.refresh(test_set)
    by_goal = {test.goal: test for test in test_set.tests}
    question, simulated = by_goal[None], by_goal["Get a refund"]
    assert question.turns[0]["input"] == "Wo ist meine Bestellung?"
    assert question.turns[0]["expect"]["response"] == "Unterwegs"
    assert question.language_code == "de"
    assert not question.simulate
    assert simulated.simulate and simulated.max_turns == 5
