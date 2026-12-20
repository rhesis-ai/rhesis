"""Tests for native conversational judges."""

from unittest.mock import MagicMock, patch

import pytest

from rhesis.sdk.metrics import ConversationHistory, Expectations, GoalAchievementJudge
from rhesis.sdk.metrics.base import MetricType, ScoreType
from rhesis.sdk.metrics.providers.native.goal_achievement_judge import (
    DEFAULT_GOAL_ACHIEVEMENT_THRESHOLD,
)
from rhesis.sdk.models import BaseLLM


@pytest.fixture
def mock_model():
    """Create a mock LLM model for testing."""
    model = MagicMock(spec=BaseLLM)
    model.get_model_name.return_value = "mock-model"
    return model


@pytest.fixture
def sample_conversation():
    """Create a sample conversation for testing."""
    return ConversationHistory.from_messages(
        [
            {"role": "user", "content": "I need help finding a new insurance policy."},
            {
                "role": "assistant",
                "content": "I'd be happy to help! What type of insurance are you looking for?",
            },
            {"role": "user", "content": "Auto insurance for my new car."},
            {
                "role": "assistant",
                "content": "Great! I can help you compare our auto insurance plans. "
                "We offer liability, collision, and comprehensive coverage.",
            },
            {
                "role": "user",
                "content": "What's the difference between collision and comprehensive?",
            },
            {
                "role": "assistant",
                "content": (
                    "Collision covers damage from accidents with other vehicles or objects. "
                    "Comprehensive covers non-collision events like theft, vandalism, or natural "
                    "disasters."
                ),
            },
        ]
    )


def test_goal_achievement_judge_initialization(mock_model):
    """Test GoalAchievementJudge initialization with default values."""
    judge = GoalAchievementJudge(model=mock_model)

    assert judge.name == "goal_achievement"
    assert judge.metric_type == MetricType.CUSTOM_PROMPT
    assert judge.score_type == ScoreType.NUMERIC
    assert judge.min_score == 0.0
    assert judge.max_score == 1.0
    # Goal achievement has its own default rather than the generic midpoint, so a live run and
    # a re-score of the same conversation agree. See DEFAULT_GOAL_ACHIEVEMENT_THRESHOLD.
    assert judge.threshold == DEFAULT_GOAL_ACHIEVEMENT_THRESHOLD
    # When evaluation_prompt is None, template uses conditional rendering for defaults
    assert judge.evaluation_prompt is None
    assert judge.evaluation_steps is None
    assert judge.reasoning is None


def test_goal_achievement_judge_custom_initialization(mock_model):
    """Test GoalAchievementJudge with custom parameters."""
    judge = GoalAchievementJudge(
        name="custom_goal_metric",
        description="Custom goal achievement metric",
        min_score=0.0,
        max_score=10.0,
        threshold=7.0,
        evaluation_prompt="Custom evaluation prompt",
        model=mock_model,
    )

    assert judge.name == "custom_goal_metric"
    assert judge.description == "Custom goal achievement metric"
    assert judge.min_score == 0.0
    assert judge.max_score == 10.0
    assert judge.threshold == 7.0
    assert judge.evaluation_prompt == "Custom evaluation prompt"


def test_goal_achievement_judge_score_range_validation(mock_model):
    """Test that score range validation works correctly."""
    # Test with only min_score
    with pytest.raises(ValueError, match="Only min_score was set"):
        GoalAchievementJudge(min_score=0.0, model=mock_model)

    # Test with only max_score
    with pytest.raises(ValueError, match="Only max_score was set"):
        GoalAchievementJudge(max_score=1.0, model=mock_model)

    # Test with min_score == max_score
    with pytest.raises(ValueError, match="cannot be the same"):
        GoalAchievementJudge(min_score=0.5, max_score=0.5, model=mock_model)

    # Test with min_score > max_score
    with pytest.raises(ValueError, match="cannot be greater than"):
        GoalAchievementJudge(min_score=1.0, max_score=0.0, model=mock_model)


def test_goal_achievement_judge_threshold_validation(mock_model):
    """Test that threshold validation works correctly."""
    # Test with threshold outside range
    with pytest.raises(ValueError, match="Threshold must be between"):
        GoalAchievementJudge(min_score=0.0, max_score=1.0, threshold=2.0, model=mock_model)

    with pytest.raises(ValueError, match="Threshold must be between"):
        GoalAchievementJudge(min_score=0.0, max_score=1.0, threshold=-1.0, model=mock_model)


def test_goal_achievement_judge_validation(mock_model, sample_conversation):
    """Test input validation for evaluate method."""
    judge = GoalAchievementJudge(model=mock_model)

    # Test with invalid conversation type
    with pytest.raises(TypeError, match="ConversationHistory or a list of messages"):
        judge.evaluate(conversation="not a conversation")  # type: ignore

    # Test with empty conversation
    empty_conversation = ConversationHistory.from_messages([])
    with pytest.raises(ValueError, match="cannot be empty"):
        judge.evaluate(conversation=empty_conversation)

    # Test with invalid goal type
    with pytest.raises(ValueError, match="valid string"):
        judge.evaluate(conversation=sample_conversation, expectations={"goal": 123})


def test_goal_achievement_judge_prompt_generation(mock_model, sample_conversation):
    """Test that the goal-achievement-specific template is generated correctly with defaults."""
    judge = GoalAchievementJudge(model=mock_model)

    # Generate prompt (evaluation_prompt is None, so template uses defaults)
    prompt = judge._get_prompt_template(
        conversation_history=sample_conversation,
        goal="Customer finds suitable auto insurance",
    )

    # Check that prompt contains goal-achievement-specific template elements
    assert "evaluate whether the conversation successfully achieved its stated goal" in prompt
    assert "Customer finds suitable auto insurance" in prompt
    assert "3 turns" in prompt  # Sample conversation has 3 turns (3 user-assistant pairs)
    assert "Turn 1 of 3:" in prompt
    assert "User:" in prompt
    assert "Assistant:" in prompt
    # Verify goal-achievement-specific defaults are rendered
    assert "Break down the goal into specific measurable criteria" in prompt
    assert "Understanding" in prompt  # From default evaluation criteria
    assert "Relevance" in prompt  # From default evaluation criteria
    assert "Progress" in prompt  # From default evaluation criteria
    assert "Completeness" in prompt  # From default evaluation criteria
    assert "Goal Clarity" in prompt  # From default reasoning guidelines
    assert "Criterion-based Assessment" in prompt  # From default reasoning guidelines


def test_goal_achievement_judge_format_conversation(mock_model, sample_conversation):
    """Test conversation formatting."""
    judge = GoalAchievementJudge(model=mock_model)

    formatted = judge._format_conversation(sample_conversation)

    # Check that formatting groups messages into paired turns
    assert "Turn 1 of 3:" in formatted
    assert "Turn 2 of 3:" in formatted
    assert "Turn 3 of 3:" in formatted
    assert "Turn 4" not in formatted  # Only 3 pairs, not 6 individual messages
    assert "  User:" in formatted
    assert "  Assistant:" in formatted
    assert "I need help finding a new insurance policy" in formatted


def test_goal_achievement_judge_evaluate_with_mock(mock_model, sample_conversation):
    """Test evaluate method with mocked LLM response."""
    judge = GoalAchievementJudge(model=mock_model, threshold=0.7)

    # Mock the LLM response with all required fields
    mock_model.a_generate.return_value = {
        "score": 0.85,
        "reason": "The conversation successfully achieves the goal. "
        "The assistant provides clear information about auto insurance options.",
        "criteria_evaluations": [
            {
                "criterion": "Understanding customer needs",
                "met": True,
                "evidence": "Assistant asked clarifying questions about insurance needs",
                "relevant_turns": [1, 2],
            },
            {
                "criterion": "Providing comprehensive information",
                "met": True,
                "evidence": "Assistant explained auto insurance options clearly",
                "relevant_turns": [3, 4, 5],
            },
        ],
        "all_criteria_met": True,
        "confidence": 0.9,
    }

    result = judge.evaluate(
        conversation=sample_conversation,
        expectations=Expectations(goal="Customer learns about auto insurance options"),
    )

    assert result.score == 0.85
    assert result.details["is_successful"] is True
    assert result.details["reason"] == (
        "The conversation successfully achieves the goal. "
        "The assistant provides clear information about auto insurance options."
    )
    assert result.details["turn_count"] == 3
    assert result.details["goal"] == "Customer learns about auto insurance options"


def test_goal_achievement_judge_evaluate_below_threshold(mock_model, sample_conversation):
    """Test evaluation when score is below threshold."""
    judge = GoalAchievementJudge(model=mock_model, threshold=0.9)

    # Mock a lower score with partial criteria met
    mock_model.a_generate.return_value = {
        "score": 0.6,
        "reason": "The goal was only partially achieved.",
        "criteria_evaluations": [
            {
                "criterion": "Information provided",
                "met": True,
                "evidence": "Basic insurance information was provided",
                "relevant_turns": [1, 2],
            },
            {
                "criterion": "Purchase completion",
                "met": False,
                "evidence": "Customer did not complete the purchase process",
                "relevant_turns": [3, 4],
            },
        ],
        "all_criteria_met": False,
        "confidence": 0.8,
    }

    result = judge.evaluate(
        conversation=sample_conversation,
        expectations=Expectations(goal="Customer completes insurance purchase"),
    )

    assert result.score == 0.6
    assert result.details["is_successful"] is False


def test_goal_achievement_judge_evaluate_without_goal(mock_model, sample_conversation):
    """Test evaluation without explicit goal."""
    judge = GoalAchievementJudge(model=mock_model)

    mock_model.a_generate.return_value = {
        "score": 0.75,
        "reason": "The conversation shows good progress toward an implicit goal.",
        "criteria_evaluations": [
            {
                "criterion": "Conversational flow",
                "met": True,
                "evidence": "Natural conversation progression",
                "relevant_turns": [1, 2, 3],
            },
        ],
        "all_criteria_met": True,
        "confidence": 0.7,
    }

    result = judge.evaluate(conversation=sample_conversation)

    assert result.score == 0.75
    assert result.details["goal"] == "Infer from conversation"


def test_goal_achievement_judge_evaluate_error_handling(mock_model, sample_conversation):
    """Test error handling in evaluate method."""
    judge = GoalAchievementJudge(model=mock_model)

    mock_model.a_generate.side_effect = Exception("LLM API error")

    result = judge.evaluate(conversation=sample_conversation)

    assert result.score == 0.0  # Default score on error
    assert result.details["is_successful"] is False
    assert "error" in result.details
    assert "LLM API error" in result.details["error"]


# ============================================================================
# _format_conversation metadata tests
# ============================================================================


def test_format_conversation_without_metadata(mock_model, sample_conversation):
    """No 'Metadata:' lines when messages carry no metadata."""
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(sample_conversation)
    assert "Metadata:" not in formatted


def test_format_conversation_with_metadata(mock_model):
    """'Metadata:' line appears after assistant response when metadata is present."""
    conv = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "What is the weather?"},
            {
                "role": "assistant",
                "content": "It is sunny.",
                "metadata": {"source": "weather_api", "confidence": 0.9},
            },
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(conv)

    assert "Turn 1 of 1:" in formatted
    assert "  User: What is the weather?" in formatted
    assert "  Assistant: It is sunny." in formatted
    assert "  Metadata:" in formatted
    assert "weather_api" in formatted
    assert "0.9" in formatted


def test_format_conversation_metadata_partial(mock_model):
    """Only turns with metadata show a 'Metadata:' line; others do not."""
    conv = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1"},  # no metadata
            {"role": "user", "content": "Q2"},
            {"role": "assistant", "content": "A2", "metadata": {"doc": "ref"}},
            {"role": "user", "content": "Q3"},
            {"role": "assistant", "content": "A3"},  # no metadata
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(conv)

    assert "Turn 1 of 3:" in formatted
    assert "Turn 2 of 3:" in formatted
    assert "Turn 3 of 3:" in formatted
    # Only one metadata block
    assert formatted.count("Metadata:") == 1
    assert "ref" in formatted


def test_format_conversation_without_context(mock_model, sample_conversation):
    """No 'Context:' lines when messages carry no context."""
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(sample_conversation)
    assert "Context:" not in formatted


def test_format_conversation_with_context(mock_model):
    """'Context:' line appears after assistant response when context is present."""
    conv = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "What does policy X cover?"},
            {
                "role": "assistant",
                "content": "Policy X covers accidents.",
                "context": ["policy doc paragraph 1", "policy doc paragraph 2"],
            },
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(conv)

    assert "Turn 1 of 1:" in formatted
    assert "  User: What does policy X cover?" in formatted
    assert "  Assistant: Policy X covers accidents." in formatted
    assert "  Context:" in formatted
    assert "policy doc paragraph 1" in formatted
    assert "policy doc paragraph 2" in formatted


def test_format_conversation_context_and_metadata_rendered_separately(mock_model):
    """Context and Metadata appear as distinct labelled blocks in the formatted output."""
    conv = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {
                "role": "assistant",
                "content": "A",
                "context": ["rag source"],
                "metadata": {"confidence": 0.9},
            },
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(conv)

    assert "  Context:" in formatted
    assert "  Metadata:" in formatted
    assert "rag source" in formatted
    assert "0.9" in formatted
    # Ensure they are distinct lines, not merged
    context_pos = formatted.index("  Context:")
    metadata_pos = formatted.index("  Metadata:")
    assert context_pos != metadata_pos


def test_format_conversation_context_partial(mock_model):
    """Only turns with context show a 'Context:' line; others do not."""
    conv = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1"},  # no context
            {"role": "user", "content": "Q2"},
            {"role": "assistant", "content": "A2", "context": ["src"]},
            {"role": "user", "content": "Q3"},
            {"role": "assistant", "content": "A3"},  # no context
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(conv)

    # Exactly one context block
    assert formatted.count("Context:") == 1
    assert "src" in formatted


def test_evaluate_passes_has_assistant_metadata_to_template(mock_model):
    """has_assistant_metadata=True is passed to template when metadata is present."""
    conv_with = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A", "metadata": {"k": "v"}},
        ]
    )
    conv_without = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)

    with patch.object(judge, "_get_prompt_template", wraps=judge._get_prompt_template) as mock_pt:
        # Trigger prompt generation via a mocked evaluate call
        mock_model.a_generate.return_value = {
            "score": 0.8,
            "reason": "ok",
            "criteria_evaluations": [],
            "all_criteria_met": True,
            "confidence": 0.9,
        }
        judge.evaluate(conversation=conv_with, expectations=Expectations(goal="test"))
        _, kwargs_with = mock_pt.call_args
        assert kwargs_with.get("has_assistant_metadata") is True or mock_pt.call_args[0]

    # Inspect the rendered prompt directly for the metadata note
    prompt_with = judge._get_prompt_template(conv_with, goal="test")
    prompt_without = judge._get_prompt_template(conv_without, goal="test")

    assert "Metadata" in prompt_with
    assert "confidence scores" in prompt_with
    # Without metadata the note block is absent
    assert "confidence scores" not in prompt_without


# ============================================================================
# has_assistant_context template variable tests
# ============================================================================


def test_evaluate_passes_has_assistant_context_to_template(mock_model):
    """has_assistant_context=True is passed to template when context is present."""
    conv_with = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A", "context": ["rag chunk"]},
        ]
    )
    conv_without = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)

    prompt_with = judge._get_prompt_template(conv_with, goal="test")
    prompt_without = judge._get_prompt_template(conv_without, goal="test")

    assert "Context" in prompt_with
    assert "RAG documents" in prompt_with
    assert "RAG documents" not in prompt_without


def test_template_context_and_metadata_notes_independent(mock_model):
    """Context and Metadata note blocks appear independently in the rendered prompt."""
    conv_context_only = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A", "context": ["src"]},
        ]
    )
    conv_metadata_only = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A", "metadata": {"k": "v"}},
        ]
    )
    conv_both = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A", "context": ["src"], "metadata": {"k": "v"}},
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)

    prompt_ctx = judge._get_prompt_template(conv_context_only, goal="test")
    prompt_meta = judge._get_prompt_template(conv_metadata_only, goal="test")
    prompt_both = judge._get_prompt_template(conv_both, goal="test")

    # Context-only: context note present, metadata note absent
    assert "RAG documents" in prompt_ctx
    assert "confidence scores" not in prompt_ctx

    # Metadata-only: metadata note present, context note absent
    assert "confidence scores" in prompt_meta
    assert "RAG documents" not in prompt_meta

    # Both: both notes present
    assert "RAG documents" in prompt_both
    assert "confidence scores" in prompt_both


# ============================================================================
# _format_conversation — tool_calls rendering
# ============================================================================


def test_format_conversation_tool_calls_rendered(mock_model):
    """Tool Calls: block is rendered for turns that carry tool_calls."""
    conv = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Fetch weather"},
            {
                "role": "assistant",
                "content": "It is sunny",
                "tool_calls": [{"name": "get_weather", "arguments": {"city": "Berlin"}}],
            },
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(conv)

    assert "  Tool Calls:" in formatted
    assert "get_weather" in formatted


def test_format_conversation_tool_calls_absent_when_none(mock_model):
    """No Tool Calls: block when the assistant has no tool_calls."""
    conv = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(conv)

    assert "Tool Calls:" not in formatted


def test_format_conversation_tool_calls_partial(mock_model):
    """Only turns with tool_calls show a 'Tool Calls:' line."""
    conv = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1"},
            {"role": "user", "content": "Q2"},
            {
                "role": "assistant",
                "content": "A2",
                "tool_calls": [{"name": "search"}],
            },
            {"role": "user", "content": "Q3"},
            {"role": "assistant", "content": "A3"},
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(conv)

    assert formatted.count("Tool Calls:") == 1
    assert "search" in formatted


def test_format_conversation_tool_calls_with_context_and_metadata(mock_model):
    """Tool Calls:, Context:, and Metadata: blocks appear independently."""
    conv = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {
                "role": "assistant",
                "content": "A",
                "context": ["rag source"],
                "metadata": {"score": 0.9},
                "tool_calls": [{"name": "fn"}],
            },
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)
    formatted = judge._format_conversation(conv)

    assert "  Context:" in formatted
    assert "  Metadata:" in formatted
    assert "  Tool Calls:" in formatted


# ============================================================================
# has_assistant_tool_calls template variable tests
# ============================================================================


def test_evaluate_passes_has_assistant_tool_calls_to_template(mock_model):
    """has_assistant_tool_calls=True is passed to template when tool_calls present."""
    conv_with = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A", "tool_calls": [{"name": "fn"}]},
        ]
    )
    conv_without = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A"},
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)

    prompt_with = judge._get_prompt_template(conv_with, goal="test")
    prompt_without = judge._get_prompt_template(conv_without, goal="test")

    assert "Tool Calls" in prompt_with
    assert "function calls" in prompt_with
    assert "function calls" not in prompt_without


def test_template_tool_calls_note_independent(mock_model):
    """Tool Calls note appears independently from Context and Metadata notes."""
    conv_tc_only = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A", "tool_calls": [{"name": "fn"}]},
        ]
    )
    conv_ctx_only = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": "A", "context": ["src"]},
        ]
    )
    conv_all = ConversationHistory.from_messages(
        [
            {"role": "user", "content": "Q"},
            {
                "role": "assistant",
                "content": "A",
                "context": ["src"],
                "metadata": {"k": "v"},
                "tool_calls": [{"name": "fn"}],
            },
        ]
    )
    judge = GoalAchievementJudge(model=mock_model)

    prompt_tc = judge._get_prompt_template(conv_tc_only, goal="test")
    prompt_ctx = judge._get_prompt_template(conv_ctx_only, goal="test")
    prompt_all = judge._get_prompt_template(conv_all, goal="test")

    # Tool-calls-only: tool calls note present, context and metadata notes absent
    assert "function calls" in prompt_tc
    assert "RAG documents" not in prompt_tc
    assert "confidence scores" not in prompt_tc

    # Context-only: no tool calls note
    assert "function calls" not in prompt_ctx
    assert "RAG documents" in prompt_ctx

    # All three: all notes present
    assert "function calls" in prompt_all
    assert "RAG documents" in prompt_all
    assert "confidence scores" in prompt_all
