"""Metrics for evaluating RAG and generation systems.

Heavy backends (native judges, DeepEval metric classes) load on first use.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

from rhesis.sdk._extras import requires_full_sdk
from rhesis.sdk.metrics.base import (
    BaseMetric,
    MetricConfig,
    MetricResult,
    UnsupportedModelType,
)
from rhesis.sdk.metrics.config.loader import MetricConfigLoader
from rhesis.sdk.metrics.constants import (
    OPERATOR_MAP,
    VALID_OPERATORS_BY_SCORE_TYPE,
    ScoreType,
    ThresholdOperator,
)
from rhesis.sdk.metrics.conversational import (
    AssistantMessage,
    ConversationalMetricBase,
    ConversationHistory,
    SystemMessage,
    ToolMessage,
    UserMessage,
)
from rhesis.sdk.metrics.expectations import Expectations, ExpectedToolCall
from rhesis.sdk.metrics.factory import MetricFactory
from rhesis.sdk.metrics.metric import Metric

if TYPE_CHECKING:
    from rhesis.sdk.metrics.providers.native.categorical_judge import CategoricalJudge
    from rhesis.sdk.metrics.providers.native.code_metric import CodeMetric
    from rhesis.sdk.metrics.providers.native.configs import JudgeInput
    from rhesis.sdk.metrics.providers.native.conversational_judge import ConversationalJudge
    from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory
    from rhesis.sdk.metrics.providers.native.goal_achievement_judge import (
        CriterionEvaluation,
        GoalAchievementJudge,
        GoalAchievementScoreResponse,
    )
    from rhesis.sdk.metrics.providers.native.numeric_judge import NumericJudge
    from rhesis.sdk.metrics.providers.native.rules import FieldRule, ResponseRule, TraceRule
    from rhesis.sdk.metrics.providers.native.tool_call_trajectory import (
        ArgumentMatch,
        ToolCallTrajectory,
        TrajectoryMatch,
    )
    from rhesis.sdk.metrics.providers.native.trajectory_judge import TrajectoryJudge
    from rhesis.sdk.metrics.saved_targets import SavedTargetReference
    from rhesis.sdk.metrics.stored import Metrics
    from rhesis.sdk.metrics.synthesizer import MetricSynthesizer
    from rhesis.sdk.metrics.targets import (
        TARGETS,
        Aggregation,
        Target,
        TargetKind,
        UnsupportedTarget,
    )

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "Metrics": ("rhesis.sdk.metrics.stored", "Metrics"),
    # Native — per-module import avoids loading all judges when only one is needed
    "CategoricalJudge": (
        "rhesis.sdk.metrics.providers.native.categorical_judge",
        "CategoricalJudge",
    ),
    "ConversationalJudge": (
        "rhesis.sdk.metrics.providers.native.conversational_judge",
        "ConversationalJudge",
    ),
    "NumericJudge": ("rhesis.sdk.metrics.providers.native.numeric_judge", "NumericJudge"),
    "GoalAchievementJudge": (
        "rhesis.sdk.metrics.providers.native.goal_achievement_judge",
        "GoalAchievementJudge",
    ),
    "CriterionEvaluation": (
        "rhesis.sdk.metrics.providers.native.goal_achievement_judge",
        "CriterionEvaluation",
    ),
    "GoalAchievementScoreResponse": (
        "rhesis.sdk.metrics.providers.native.goal_achievement_judge",
        "GoalAchievementScoreResponse",
    ),
    "CodeMetric": ("rhesis.sdk.metrics.providers.native.code_metric", "CodeMetric"),
    "TraceRule": ("rhesis.sdk.metrics.providers.native.rules", "TraceRule"),
    "FieldRule": ("rhesis.sdk.metrics.providers.native.rules", "FieldRule"),
    "ResponseRule": ("rhesis.sdk.metrics.providers.native.rules", "ResponseRule"),
    "ToolCallTrajectory": (
        "rhesis.sdk.metrics.providers.native.tool_call_trajectory",
        "ToolCallTrajectory",
    ),
    "TrajectoryMatch": (
        "rhesis.sdk.metrics.providers.native.tool_call_trajectory",
        "TrajectoryMatch",
    ),
    "ArgumentMatch": (
        "rhesis.sdk.metrics.providers.native.tool_call_trajectory",
        "ArgumentMatch",
    ),
    "TrajectoryJudge": (
        "rhesis.sdk.metrics.providers.native.trajectory_judge",
        "TrajectoryJudge",
    ),
    "JudgeInput": ("rhesis.sdk.metrics.providers.native.configs", "JudgeInput"),
    "Target": ("rhesis.sdk.metrics.targets", "Target"),
    "TargetKind": ("rhesis.sdk.metrics.targets", "TargetKind"),
    "UnsupportedTarget": ("rhesis.sdk.metrics.targets", "UnsupportedTarget"),
    "Aggregation": ("rhesis.sdk.metrics.targets", "Aggregation"),
    "TARGETS": ("rhesis.sdk.metrics.targets", "TARGETS"),
    "SavedTargetReference": ("rhesis.sdk.metrics.saved_targets", "SavedTargetReference"),
    "RhesisMetricFactory": (
        "rhesis.sdk.metrics.providers.native.factory",
        "RhesisMetricFactory",
    ),
    "MetricSynthesizer": (
        "rhesis.sdk.metrics.synthesizer",
        "MetricSynthesizer",
    ),
}

_DEEPEVAL_NAMES = frozenset(
    {
        "DeepEvalMetricFactory",
        "DeepEvalAnswerRelevancy",
        "DeepEvalBias",
        "DeepEvalContextualPrecision",
        "DeepEvalContextualRecall",
        "DeepEvalContextualRelevancy",
        "DeepEvalFaithfulness",
        "DeepEvalMisuse",
        "DeepEvalNonAdvice",
        "DeepEvalPIILeakage",
        "DeepEvalRoleViolation",
        "DeepEvalToxicity",
        "DeepTeamSafety",
        "DeepTeamIllegal",
        "DeepEvalTurnRelevancy",
        "DeepEvalRoleAdherence",
        "DeepEvalKnowledgeRetention",
        "DeepEvalConversationCompleteness",
        "DeepEvalGoalAccuracy",
        "DeepEvalToolUse",
    }
)


def __getattr__(name: str):
    spec = _LAZY_EXPORTS.get(name)
    if spec is not None:
        module_name, attr_name = spec
        mod = importlib.import_module(module_name)
        return getattr(mod, attr_name)
    if name in _DEEPEVAL_NAMES:
        with requires_full_sdk(name):
            from rhesis.sdk.metrics.providers import deepeval

            return getattr(deepeval, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)


__all__ = [
    "Metric",
    "Metrics",
    # Base metrics
    "BaseMetric",
    "MetricConfig",
    "MetricResult",
    "Expectations",
    "ExpectedToolCall",
    "UnsupportedModelType",
    "Target",
    "TargetKind",
    "UnsupportedTarget",
    "Aggregation",
    "TARGETS",
    "SavedTargetReference",
    "MetricConfigLoader",
    "MetricFactory",
    "MetricSynthesizer",
    # Conversational metrics
    "ConversationalMetricBase",
    "ConversationHistory",
    "UserMessage",
    "AssistantMessage",
    "ToolMessage",
    "SystemMessage",
    # Types and utilities
    "ScoreType",
    "ThresholdOperator",
    "OPERATOR_MAP",
    "VALID_OPERATORS_BY_SCORE_TYPE",
    # DeepEval
    "DeepEvalMetricFactory",
    "DeepEvalAnswerRelevancy",
    "DeepEvalBias",
    "DeepEvalContextualPrecision",
    "DeepEvalContextualRecall",
    "DeepEvalContextualRelevancy",
    "DeepEvalFaithfulness",
    "DeepEvalMisuse",
    "DeepEvalNonAdvice",
    "DeepEvalPIILeakage",
    "DeepEvalRoleViolation",
    "DeepEvalToxicity",
    "DeepTeamSafety",
    "DeepTeamIllegal",
    "DeepEvalTurnRelevancy",
    "DeepEvalRoleAdherence",
    "DeepEvalKnowledgeRetention",
    "DeepEvalConversationCompleteness",
    "DeepEvalGoalAccuracy",
    "DeepEvalToolUse",
    # Rhesis native
    "RhesisMetricFactory",
    "CategoricalJudge",
    "NumericJudge",
    "ConversationalJudge",
    "GoalAchievementJudge",
    "CriterionEvaluation",
    "GoalAchievementScoreResponse",
    "CodeMetric",
    "TraceRule",
    "FieldRule",
    "ResponseRule",
    "ToolCallTrajectory",
    "TrajectoryMatch",
    "ArgumentMatch",
    "TrajectoryJudge",
    "JudgeInput",
]
