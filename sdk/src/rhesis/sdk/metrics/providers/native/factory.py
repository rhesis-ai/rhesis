from typing import ClassVar, List

from rhesis.sdk.metrics.base import BaseMetric, BaseMetricFactory
from rhesis.sdk.metrics.providers.native.categorical_judge import CategoricalJudge
from rhesis.sdk.metrics.providers.native.code_metric import CodeMetric
from rhesis.sdk.metrics.providers.native.configs import (
    JUDGE_INPUT_KEY,
    TRACE_TEXT_MAX_CHARS_KEY,
)
from rhesis.sdk.metrics.providers.native.conversational_judge import ConversationalJudge
from rhesis.sdk.metrics.providers.native.goal_achievement_judge import GoalAchievementJudge
from rhesis.sdk.metrics.providers.native.numeric_judge import NumericJudge
from rhesis.sdk.metrics.providers.native.rules import FieldRule, ResponseRule
from rhesis.sdk.metrics.providers.native.tool_call_trajectory import ToolCallTrajectory
from rhesis.sdk.metrics.providers.native.trajectory_judge import TrajectoryJudge


class RhesisMetricFactory(BaseMetricFactory):
    """Factory for creating Rhesis' custom metric instances."""

    _metrics: ClassVar[dict[str, type[BaseMetric]]] = {
        "CategoricalJudge": CategoricalJudge,
        "ConversationalJudge": ConversationalJudge,
        "NumericJudge": NumericJudge,
        "GoalAchievementJudge": GoalAchievementJudge,
        "ToolCallTrajectory": ToolCallTrajectory,
        "FieldRule": FieldRule,
        "ResponseRule": ResponseRule,
        "TrajectoryJudge": TrajectoryJudge,
        "CodeMetric": CodeMetric,
    }

    # Common parameters supported by all metrics
    _common_params: ClassVar[set[str]] = {"model"}

    # Base parameters from MetricConfig (inherited by all configs)
    _base_metric_params: ClassVar[set[str]] = {
        "name",
        "description",
        "metric_type",
        "target",
        "score_type",
        "requires_ground_truth",
        "requires_context",
        "backend",
        "class_name",
    }

    # Base judge parameters from BaseJudgeConfig (inherited by all judge configs)
    _base_judge_params: ClassVar[set[str]] = {
        "evaluation_prompt",
        "evaluation_steps",
        "reasoning",
        "evaluation_examples",
        JUDGE_INPUT_KEY,
        TRACE_TEXT_MAX_CHARS_KEY,
    }

    # Numeric scoring parameters (for NumericJudgeConfig and ConversationalNumericConfig)
    _numeric_params: ClassVar[set[str]] = {
        "min_score",
        "max_score",
        "threshold",
        "threshold_operator",
    }

    # Categorical-specific params (subset of base params that CategoricalJudge accepts)
    # Note: CategoricalJudge hardcodes score_type and metric_type, so they're not in __init__
    _categorical_base_params: ClassVar[set[str]] = {
        "name",
        "description",
        "requires_ground_truth",
        "requires_context",
        "target",
    }

    # Metric-specific parameters (in addition to common, base metric, and base judge params)
    _supported_params: ClassVar[dict[str, set[str]]] = {
        "CategoricalJudge": _categorical_base_params
        | _base_judge_params
        | {
            "categories",
            "passing_categories",
        },
        "ConversationalJudge": _base_metric_params | _base_judge_params | _numeric_params,
        "NumericJudge": _base_metric_params | _base_judge_params | _numeric_params,
        "GoalAchievementJudge": _base_metric_params | _base_judge_params | _numeric_params,
        "ToolCallTrajectory": {"name", "description", "target", "match", "arguments"},
        "FieldRule": {
            "name",
            "description",
            "target",
            "field",
            "op",
            "value",
            "negate",
            "span_kind",
            "span_name",
        },
        "ResponseRule": {"name", "description", "target", "match", "similarity", "min_similarity"},
        # Its scores run from 0 to 1, and it always reads the trace.
        "TrajectoryJudge": {"name", "description", "target", "threshold"} | _base_judge_params,
        "CodeMetric": {"id", "name", "description", "target", "code"},
    }

    # Define required parameters for each metric class
    _required_params: ClassVar[dict[str, set[str]]] = {
        "CategoricalJudge": {"categories", "passing_categories"},
        "ConversationalJudge": set(),  # All params are optional with defaults
        "NumericJudge": {"evaluation_prompt"},
        "GoalAchievementJudge": set(),  # All params are optional with defaults
        "ToolCallTrajectory": set(),
        "FieldRule": {"field", "op"},
        "ResponseRule": set(),
        "TrajectoryJudge": set(),
        "CodeMetric": {"code"},
    }

    def metric_class(self, class_name: str) -> type[BaseMetric]:
        """The class ``create`` would build for ``class_name``."""
        return self._metrics[class_name]

    def create(self, class_name: str, **kwargs) -> BaseMetric:
        """Create a metric instance using class name.

        Args:
            class_name: The class name to instantiate (e.g., 'NumericJudge')
            **kwargs: Additional parameters to pass to the class constructor

        Returns:
            BaseMetric: An instance of the specified metric class

        Raises:
            ValueError: If the specified class doesn't exist in this module
        """
        if class_name not in self._metrics:
            available_classes = list(self._metrics.keys())
            raise ValueError(
                f"Unknown metric class: {class_name}. Available classes: {available_classes}"
            )

        # Extract parameters from the 'parameters' dictionary if present
        parameters = (
            kwargs.pop("parameters", {}) if isinstance(kwargs.get("parameters"), dict) else {}
        )

        # Combine parameters with kwargs, with kwargs taking precedence
        combined_kwargs = {**parameters, **kwargs}

        # Set the name parameter if not present
        if "name" not in combined_kwargs and class_name in self._metrics:
            # Use class name as a fallback for the name
            combined_kwargs["name"] = class_name.lower()

        # Check for required parameters
        required_params = self._required_params.get(class_name, set())
        missing_params = required_params - set(combined_kwargs.keys())
        if missing_params:
            raise ValueError(
                f"Missing required parameters for {class_name}: {missing_params}. "
                f"Provided parameters: {set(combined_kwargs.keys())}"
            )

        # Merge common params with metric-specific params
        metric_params = self._supported_params.get(class_name, set())
        supported_params = self._common_params | metric_params

        # Filter kwargs to only include supported parameters for this class
        filtered_kwargs = {k: v for k, v in combined_kwargs.items() if k in supported_params}

        return self._metrics[class_name](**filtered_kwargs)

    def list_supported_metrics(self) -> List[str]:
        """List available metric class names."""
        return list(self._metrics.keys())
