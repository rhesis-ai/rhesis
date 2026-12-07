"""
Test current task execution flow (baseline regression tests).

These tests validate the test execution orchestration that uses metrics,
focusing on the interfaces between components.
"""

import pytest

from rhesis.backend.jobs.execution.conversation import first_turn
from rhesis.backend.jobs.execution.executors.data import get_test


class TestTaskExecution:
    """Test current task execution flow (baseline)."""

    @pytest.fixture
    def test_prompt(self, test_db, test_org_id, authenticated_user_id):
        """Create a test prompt."""
        from rhesis.backend.app import models

        prompt = models.Prompt(
            content="What is 2+2?",
            expected_response="4",
            language_code="en",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(prompt)
        test_db.commit()
        test_db.refresh(prompt)
        return prompt

    @pytest.fixture
    def test_with_prompt(
        self,
        test_db,
        test_org_id,
        authenticated_user_id,
        test_prompt,
        test_requirement_with_metrics,
    ):
        """Create a test with prompt and requirement."""
        from rhesis.backend.app import models

        test = models.Test(
            prompt_id=test_prompt.id,
            turns=[{"input": "What is 2+2?", "expect": {"response": "4"}}],
            requirement_id=test_requirement_with_metrics.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test)
        test_db.commit()
        test_db.refresh(test)
        return test

    def test_get_test(self, test_db, test_with_prompt, test_org_id):
        """The test is loaded, and its first turn gives the input and expected response."""
        test = get_test(db=test_db, test_id=str(test_with_prompt.id), organization_id=test_org_id)

        assert test.id == test_with_prompt.id
        assert first_turn(test) == ("What is 2+2?", "4")

    def test_get_test_missing_test(self, test_db, test_org_id):
        from uuid import uuid4

        with pytest.raises(ValueError, match="not found"):
            get_test(db=test_db, test_id=str(uuid4()), organization_id=test_org_id)

    def test_first_turn_of_a_test_without_turns_is_empty(
        self, test_db, test_org_id, authenticated_user_id, test_requirement_with_metrics
    ):
        from rhesis.backend.app import models

        test = models.Test(
            requirement_id=test_requirement_with_metrics.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test)
        test_db.commit()

        loaded = get_test(db=test_db, test_id=str(test.id), organization_id=test_org_id)
        assert first_turn(loaded) == ("", "")
