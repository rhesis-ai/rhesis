"""
Test current task execution flow (baseline regression tests).

These tests validate the test execution orchestration that uses metrics,
focusing on the interfaces between components.
"""

import pytest

from rhesis.backend.jobs.execution.executors.data import get_test


class TestTaskExecution:
    """Test current task execution flow (baseline)."""

    @pytest.fixture
    def test_with_message(
        self,
        test_db,
        test_org_id,
        authenticated_user_id,
        test_requirement_with_metrics,
    ):
        """Create a test with one message and a requirement."""
        from rhesis.backend.app import models

        test = models.Test(
            messages=[{"role": "user", "content": "What is 2+2?"}],
            expect_data={"replies": [{"response": "4"}]},
            requirement_id=test_requirement_with_metrics.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test)
        test_db.commit()
        test_db.refresh(test)
        return test

    def test_get_test(self, test_db, test_with_message, test_org_id):
        """The test is loaded with its messages."""
        test = get_test(db=test_db, test_id=str(test_with_message.id), organization_id=test_org_id)

        assert test.id == test_with_message.id
        assert test.messages == [{"role": "user", "content": "What is 2+2?"}]
        assert test.expect_data == {"replies": [{"response": "4"}]}

    def test_get_test_missing_test(self, test_db, test_org_id):
        from uuid import uuid4

        with pytest.raises(ValueError, match="not found"):
            get_test(db=test_db, test_id=str(uuid4()), organization_id=test_org_id)
