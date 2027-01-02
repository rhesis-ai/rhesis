"""Configuration classes for native judge metrics.

This module provides base configuration classes and validation functions to reduce duplication
between single-turn and conversational metrics configurations.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Dict, List, Optional, Union

from rhesis.sdk.metrics.base import MetricConfig, ScoreType
from rhesis.sdk.metrics.constants import ThresholdOperator


class JudgeInput(StrEnum):
    """What a judge reads of the unit it judges."""

    INPUT_OUTPUT = "input_output"
    """The input and output, with the context, metadata and tool calls beside them."""
    TRACE = "trace"
    """The unit's spans as numbered text; the judge cites the spans its score rests on."""


#: The settings a judge keeps in its stored config.
JUDGE_INPUT_KEY = "judge_input"
TRACE_TEXT_MAX_CHARS_KEY = "trace_text_max_chars"
#: Judges that can read the trace; named when another judge refuses it.
TRACE_JUDGES = ("Judge", "TrajectoryJudge")


def check_judge_input(
    judge_input: Union[JudgeInput, str, None],
    trace_text_max_chars: Optional[int] = None,
    reads_trace: bool = True,
    class_name: str = "This judge",
) -> JudgeInput:
    """``judge_input`` as a ``JudgeInput``, or a ValueError naming what is wrong."""
    from rhesis.sdk.metrics.trace_text import TRACE_TEXT_MAX_LIMIT, TRACE_TEXT_MIN_LIMIT

    try:
        value = JudgeInput(judge_input or JudgeInput.INPUT_OUTPUT)
    except ValueError:
        choices = ", ".join(choice.value for choice in JudgeInput)
        raise ValueError(f"judge_input must be one of {choices}, not {judge_input!r}") from None
    if value is JudgeInput.TRACE and not reads_trace:
        raise ValueError(
            f"{class_name} reads the conversation, not the trace. Judges that read the "
            f"trace: {', '.join(TRACE_JUDGES)}."
        )
    limit = trace_text_max_chars
    if limit is not None and (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not TRACE_TEXT_MIN_LIMIT <= limit <= TRACE_TEXT_MAX_LIMIT
    ):
        raise ValueError(
            f"trace_text_max_chars must be a whole number from {TRACE_TEXT_MIN_LIMIT:,} to "
            f"{TRACE_TEXT_MAX_LIMIT:,}, not {limit!r}"
        )
    return value


def check_judge_settings(
    settings: Dict[str, Any], reads_trace: bool = True, class_name: str = "This judge"
) -> Dict[str, Any]:
    """A judge's stored settings, with ``judge_input`` and ``trace_text_max_chars`` checked."""
    check_judge_input(
        settings.get(JUDGE_INPUT_KEY),
        settings.get(TRACE_TEXT_MAX_CHARS_KEY),
        reads_trace,
        class_name,
    )
    return settings


@dataclass
class BaseJudgeConfig(MetricConfig):
    """
    Base configuration for all judge metrics.

    Includes fields common to both single-turn and conversational judges:
    - evaluation_prompt: Main evaluation criteria
    - evaluation_steps: Step-by-step evaluation process
    - reasoning: Reasoning guidelines
    - evaluation_examples: Examples to guide evaluation
    - judge_input: what the judge reads, the input and output or the trace
    - trace_text_max_chars: the most characters of trace text, when it reads the trace
    """

    evaluation_prompt: Optional[str] = None
    evaluation_steps: Optional[str] = None
    reasoning: Optional[str] = None
    evaluation_examples: Optional[str] = None
    judge_input: Union[JudgeInput, str] = JudgeInput.INPUT_OUTPUT
    trace_text_max_chars: Optional[int] = None

    def __post_init__(self):
        self.judge_input = check_judge_input(self.judge_input, self.trace_text_max_chars)
        return super().__post_init__()


def validate_score_range(min_score: Optional[float], max_score: Optional[float]) -> None:
    """
    Validate that min_score and max_score are provided together and are valid.

    Args:
        min_score: Minimum score value
        max_score: Maximum score value

    Raises:
        ValueError: If only one of min_score or max_score is provided
        ValueError: If min_score and max_score are the same
        ValueError: If min_score is greater than max_score
    """
    if min_score is not None and max_score is None:
        raise ValueError("Only min_score was set, please set max_score")

    if min_score is None and max_score is not None:
        raise ValueError("Only max_score was set, please set min_score")

    if min_score is not None and max_score is not None and min_score == max_score:
        raise ValueError("min_score and max_score cannot be the same")

    if min_score is not None and max_score is not None and min_score > max_score:
        raise ValueError("min_score cannot be greater than max_score")


def set_score_parameters(
    config: Union["NumericConfig", "JudgeConfig"],
    min_score: Optional[float],
    max_score: Optional[float],
    threshold: Optional[float],
) -> None:
    """
    Set up score parameters with validation and defaults.

    This function sets the min_score, max_score, and threshold values with appropriate
    defaults and validation.

    Args:
        config: The config object to update
        min_score: Minimum possible score (defaults to 0.0)
        max_score: Maximum possible score (defaults to 1.0)
        threshold: Success threshold (defaults to midpoint)

    Raises:
        ValueError: If threshold is outside the [min_score, max_score] range
    """
    # For numeric scores, we need min_score, max_score, and threshold
    config.min_score = min_score if min_score is not None else 0
    config.max_score = max_score if max_score is not None else 1

    if threshold is None:
        config.threshold = config.min_score + (config.max_score - config.min_score) / 2
    else:
        config.threshold = threshold

    if not (config.min_score <= config.threshold <= config.max_score):
        raise ValueError(f"Threshold must be between {config.min_score} and {config.max_score}")


def initialize_numeric_config(
    config: Union["NumericConfig", "JudgeConfig"],
) -> None:
    """
    Shared initialization for numeric config classes.

    This function handles common initialization tasks for both single-turn
    and conversational numeric judge configs:
    - Convert string threshold_operator to enum
    - Validate score range
    - Set up score parameters

    Args:
        config: The config object to initialize
    """
    # Convert string to enum if needed
    if isinstance(config.threshold_operator, str):
        config.threshold_operator = ThresholdOperator(config.threshold_operator)
    validate_score_range(config.min_score, config.max_score)
    set_score_parameters(config, config.min_score, config.max_score, config.threshold)


@dataclass
class NumericConfig(BaseJudgeConfig):
    """Configuration of a judge that answers with a score."""

    min_score: Optional[float] = None
    max_score: Optional[float] = None
    threshold: Optional[float] = None
    threshold_operator: Optional[Union[ThresholdOperator, str]] = (
        ThresholdOperator.GREATER_THAN_OR_EQUAL
    )

    def __post_init__(self):
        initialize_numeric_config(self)
        super().__post_init__()


@dataclass
class JudgeConfig(BaseJudgeConfig):
    """Configuration of a ``Judge``, which answers with a score or with a category.

    ``score_type`` says which, and is read from the categories when it isn't given. The other
    kind's settings are cleared: a stored metric can hold some from before it changed.
    """

    categories: Optional[List[str]] = None
    passing_categories: Optional[Union[str, List[str]]] = None
    threshold_operator: Optional[Union[ThresholdOperator, str]] = None

    def __post_init__(self):
        if self.score_type is None:
            by_category = self.categories is not None or self.passing_categories is not None
        else:
            value = getattr(self.score_type, "value", self.score_type)
            by_category = value.lower() == ScoreType.CATEGORICAL
        if by_category:
            self.score_type = ScoreType.CATEGORICAL
            self.min_score = self.max_score = self.threshold = self.threshold_operator = None
            self._check_categories()
        else:
            self.score_type = ScoreType.NUMERIC
            self.categories = self.passing_categories = None
            if self.threshold_operator is None:
                self.threshold_operator = ThresholdOperator.GREATER_THAN_OR_EQUAL
            initialize_numeric_config(self)
        super().__post_init__()

    @property
    def answers_by_category(self) -> bool:
        return self.score_type == ScoreType.CATEGORICAL

    def _check_categories(self) -> None:
        self._validate_categories()
        self._validate_passing_categories()
        self._normalize_passing_categories()
        self._validate_passing_categories_not_empty()
        self._validate_passing_categories_subset()

    def _validate_categories(self) -> None:
        """
        Validate that categories is a valid list with at least 2 scores.

        Raises:
            ValueError: If categories is not a list or has fewer than 2 items
        """
        if not isinstance(self.categories, list) or len(self.categories) < 2:
            raise ValueError(
                f"categories must be a list with at least 2 scores, got: {self.categories}"
            )

    def _validate_passing_categories(self) -> None:
        """
        Validate that passing_categories is a string or list with at least one value.

        Raises:
            ValueError: If passing_categories is not a string or list
            ValueError: If passing_categories is an empty list
        """
        if not isinstance(self.passing_categories, (str, list)):
            raise ValueError(
                f"passing_categories must be a string or list, got: {type(self.passing_categories)}"
            )

        # Check if it's an empty list (strings will be checked after normalization)
        if isinstance(self.passing_categories, list) and len(self.passing_categories) == 0:
            raise ValueError("passing_categories must contain at least one category")

    def _normalize_passing_categories(self) -> None:
        """
        Convert string passing_categories to list for consistent handling.

        This method ensures that passing_categories is always a list, converting
        single string values to single-item lists.
        """
        if isinstance(self.passing_categories, str):
            self.passing_categories = [self.passing_categories]

    def _validate_passing_categories_not_empty(self) -> None:
        """
        Validate that passing_categories has at least one category after normalization.

        This validation runs after _normalize_passing_categories to ensure that
        even after converting strings to lists, we have at least one passing category.

        Raises:
            ValueError: If passing_categories is empty after normalization
        """
        if not self.passing_categories or len(self.passing_categories) == 0:
            raise ValueError(
                "passing_categories must contain at least one category. "
                "At least one category must be marked as passing for the metric to be valid."
            )

    def _validate_passing_categories_subset(self) -> None:
        """
        Validate that passing_categories is a subset of categories.

        Raises:
            ValueError: If passing_categories contains values not in categories
            ValueError: If passing_categories has more items than categories
        """
        if len(self.passing_categories) > len(self.categories):
            raise ValueError(
                f"The number of passing_categories ({len(self.passing_categories)}) must be "
                f"less than or equal to the number of categories ({len(self.categories)})"
            )

        if not set(self.passing_categories).issubset(set(self.categories)):
            missing_scores = set(self.passing_categories) - set(self.categories)
            raise ValueError(
                f"Each value in passing_categories must be present in categories. "
                f"Missing scores: {missing_scores}\n"
                f"Given passing_categories: {self.passing_categories}\n"
                f"Given categories: {self.categories}"
            )
