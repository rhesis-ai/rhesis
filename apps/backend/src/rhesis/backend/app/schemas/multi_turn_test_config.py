"""
Schema for multi-turn test configuration stored in test.test_configuration JSON field.

This is separate from the TestConfiguration entity - this validates the JSON
stored in the test's test_configuration attribute for multi-turn tests.
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: Where a test's expected tool calls live in ``test_configuration``, for either test type.
EXPECTED_TOOL_CALLS_KEY = "expected_tool_calls"
#: A multi-turn test's expected tool calls turn by turn: item i is turn i+1's, null where the
#: test doesn't say.
EXPECTED_TOOL_CALLS_PER_TURN_KEY = "expected_tool_calls_per_turn"


class ExpectedToolCall(BaseModel):
    """A tool call a test expects. Mirrors the SDK's ``ExpectedToolCall``, which core
    installs don't have."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    arguments: Optional[Dict[str, Any]] = None


class MultiTurnTestConfig(BaseModel):
    """
    Configuration for multi-turn tests.

    Stored in test.test_configuration JSONB column when test_type is multi-turn.
    These fields define how Penelope should execute the test.
    """

    goal: str = Field(
        ...,
        min_length=1,
        max_length=5000,
        description="What the target SHOULD do - success criteria (required)",
    )
    instructions: Optional[str] = Field(
        None,
        max_length=10000,
        description="HOW Penelope should conduct the test - methodology (optional)",
    )
    restrictions: Optional[str] = Field(
        None,
        max_length=10000,
        description="What the target MUST NOT do - forbidden requirements (optional)",
    )
    scenario: Optional[str] = Field(
        None,
        max_length=5000,
        description="Context and persona for the test (optional)",
    )
    max_turns: Optional[int] = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum number of conversation turns (default: 10, max: 50)",
    )
    min_turns: Optional[int] = Field(
        default=None,
        ge=1,
        le=50,
        description=(
            "Turns to complete before the conversation may end. When unset, it can end as soon as "
            "the instructions are carried out"
        ),
    )

    expected_tool_calls: Optional[List[ExpectedToolCall]] = Field(
        None,
        description="Tools the target should call over the conversation, in order (optional)",
    )
    expected_tool_calls_per_turn: Optional[List[Optional[List[ExpectedToolCall]]]] = Field(
        None,
        max_length=50,
        description=(
            "Tools the target should call in each turn: item i is turn i+1's calls, in "
            "order, null where the test doesn't say (optional)"
        ),
    )

    @field_validator("goal", "instructions", "restrictions", "scenario", mode="before")
    @classmethod
    def strip_whitespace(cls, v: Any) -> Any:
        """Strip leading/trailing whitespace before the length checks, so a blank goal
        is refused rather than stored as no goal."""
        if not isinstance(v, str):
            return v
        stripped = v.strip()
        return stripped if stripped else None

    @model_validator(mode="after")
    def min_turns_within_max(self) -> "MultiTurnTestConfig":
        if (
            self.min_turns is not None
            and self.max_turns is not None
            and self.min_turns > self.max_turns
        ):
            raise ValueError("min_turns cannot be above max_turns")
        return self

    model_config = {"extra": "forbid"}  # Don't allow additional fields


def validate_multi_turn_config(config_dict: dict) -> MultiTurnTestConfig:
    """
    Validate a test_configuration dict for multi-turn tests.

    Args:
        config_dict: Dictionary to validate

    Returns:
        Validated MultiTurnTestConfig instance

    Raises:
        ValidationError: If validation fails
    """
    return MultiTurnTestConfig.model_validate(config_dict)
