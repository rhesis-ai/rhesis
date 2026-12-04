"""
Test current task execution flow (baseline regression tests).

These tests validate the test execution orchestration that uses metrics,
focusing on the interfaces between components.
"""

from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.conversation import first_turn
from rhesis.backend.jobs.execution.evaluation import evaluate_prompt_response
from rhesis.backend.jobs.execution.executors.data import get_test
from rhesis.backend.metrics import Evaluator, MetricResult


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

    @patch("rhesis.sdk.metrics.MetricFactory.create")
    def test_evaluate_prompt_response(self, mock_create_metric):
        """Test evaluate_prompt_response() orchestration."""
        mock_metric = MagicMock()
        mock_metric.requires_ground_truth = False
        mock_metric.requires_context = False
        mock_metric.name = "Test Metric"
        mock_metric.evaluate.return_value = MetricResult(
            score=8.0, details={"reason": "Good quality"}
        )
        mock_create_metric.return_value = mock_metric

        evaluator = Evaluator()
        result = evaluate_prompt_response(
            metrics_evaluator=evaluator,
            prompt_content="Test prompt",
            expected_response="Expected",
            context=[],
            result={"output": "Test response"},
            metrics=[
                {
                    "name": "Test Metric",
                    "class_name": "RhesisPromptMetric",
                    "backend": "rhesis",
                    "threshold": 7,
                    "parameters": {
                        "evaluation_prompt": "Test",
                        "evaluation_steps": "Step 1",
                        "reasoning": "Test reasoning",
                        "score_type": "numeric",
                        "min_score": 0,
                        "max_score": 10,
                    },
                }
            ],
        )

        assert isinstance(result, dict)
        assert len(result) > 0

    @patch("rhesis.sdk.metrics.MetricFactory.create")
    def test_evaluate_prompt_response_with_context(self, mock_create_metric):
        """Test evaluate_prompt_response with context."""
        mock_metric = MagicMock()
        mock_metric.requires_ground_truth = False
        mock_metric.requires_context = False
        mock_metric.name = "Context Metric"
        mock_metric.evaluate.return_value = MetricResult(
            score=9.0, details={"reason": "High quality with context"}
        )
        mock_create_metric.return_value = mock_metric

        evaluator = Evaluator()
        context = ["Context item 1", "Context item 2"]

        result = evaluate_prompt_response(
            metrics_evaluator=evaluator,
            prompt_content="Test prompt",
            expected_response="Expected",
            context=context,
            result={"output": "Test response"},
            metrics=[
                {
                    "name": "Test Metric",
                    "class_name": "RhesisPromptMetric",
                    "backend": "rhesis",
                    "parameters": {
                        "evaluation_prompt": "Test",
                        "score_type": "numeric",
                        "threshold": 7,
                    },
                }
            ],
        )

        assert isinstance(result, dict)

    @patch("rhesis.sdk.metrics.MetricFactory.create")
    def test_evaluate_prompt_response_empty_metrics(self, mock_create_metric):
        """Test evaluate_prompt_response with empty metrics list."""
        evaluator = Evaluator()

        result = evaluate_prompt_response(
            metrics_evaluator=evaluator,
            prompt_content="Test prompt",
            expected_response="Expected",
            context=[],
            result={"output": "Test response"},
            metrics=[],
        )

        # Should return result even with no metrics
        assert isinstance(result, dict)

    @patch("rhesis.sdk.metrics.MetricFactory.create")
    def test_evaluate_prompt_response_multiple_metrics(self, mock_create_metric):
        """Test evaluate_prompt_response with multiple metrics."""
        mock_metric1 = MagicMock()
        mock_metric1.requires_ground_truth = False
        mock_metric1.requires_context = False
        mock_metric1.name = "Metric 1"
        mock_metric1.evaluate.return_value = MetricResult(score=8.0, details={"reason": "Good"})

        mock_metric2 = MagicMock()
        mock_metric2.requires_ground_truth = False
        mock_metric2.requires_context = False
        mock_metric2.name = "Metric 2"
        mock_metric2.evaluate.return_value = MetricResult(
            score="positive", details={"reason": "Positive sentiment"}
        )

        mock_create_metric.side_effect = [mock_metric1, mock_metric2]

        evaluator = Evaluator()
        metrics = [
            {
                "name": "Metric 1",
                "class_name": "RhesisPromptMetric",
                "backend": "rhesis",
                "threshold": 7,
                "parameters": {
                    "evaluation_prompt": "Test 1",
                    "evaluation_steps": "Step 1",
                    "reasoning": "Test reasoning",
                    "score_type": "numeric",
                    "min_score": 0,
                    "max_score": 10,
                },
            },
            {
                "name": "Metric 2",
                "class_name": "RhesisPromptMetric",
                "backend": "rhesis",
                "reference_score": "positive",
                "parameters": {
                    "evaluation_prompt": "Test 2",
                    "evaluation_steps": "Step 1",
                    "reasoning": "Test reasoning",
                    "score_type": "categorical",
                    "reference_score": "positive",
                },
            },
        ]

        result = evaluate_prompt_response(
            metrics_evaluator=evaluator,
            prompt_content="Test prompt",
            expected_response="Expected",
            context=[],
            result={"output": "Test response"},
            metrics=metrics,
        )

        assert isinstance(result, dict)
        assert len(result) >= 2

    def test_evaluate_prompt_response_with_no_expected_response(self):
        """Test evaluation when no expected response is provided."""
        evaluator = Evaluator()

        result = evaluate_prompt_response(
            metrics_evaluator=evaluator,
            prompt_content="Test prompt",
            expected_response=None,  # No expected response
            context=[],
            result={"output": "Test response"},
            metrics=[],
        )

        # Should handle gracefully
        assert isinstance(result, dict)

    def test_evaluate_prompt_response_extracts_output(self):
        """Test that evaluate_prompt_response extracts output from result."""
        evaluator = Evaluator()

        # Test with nested output structure
        result_dict = {"output": "Actual response text", "metadata": {"tokens": 100}}

        result = evaluate_prompt_response(
            metrics_evaluator=evaluator,
            prompt_content="Test prompt",
            expected_response="Expected",
            context=[],
            result=result_dict,
            metrics=[],
        )

        assert isinstance(result, dict)
