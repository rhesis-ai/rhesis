"""
Pydantic schemas for structured outputs in Penelope.

These schemas enable structured output from LLMs, eliminating the need
for text parsing and making tool calls more reliable.

Note: Base message types (UserMessage, SystemMessage) are imported from SDK.
Penelope extends AssistantMessage and ToolMessage with strongly-typed tool calls
for better type safety in the agent loop.
"""

from enum import Enum
from typing import List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

# Import base conversation types from SDK
from rhesis.sdk.metrics.conversational import (
    ConversationHistory,
    SystemMessage,
    UserMessage,
)

# Penelope-specific: Strongly-typed tool call structures
# These provide better type safety than SDK's generic Dict[str, Any] approach


class FunctionCall(BaseModel):
    """Function call specification in standard message format."""

    name: str = Field(description="The name of the function to call")
    arguments: str = Field(description="The arguments to pass to the function, as a JSON string")


class MessageToolCall(BaseModel):
    """Tool call specification in standard message format."""

    id: str = Field(description="Unique identifier for this tool call")
    type: Literal["function"] = Field(default="function", description="The type of tool call")
    function: FunctionCall = Field(description="The function to call")


class AssistantMessage(BaseModel):
    """
    Assistant message with strongly-typed tool calls.

    Extends SDK's base AssistantMessage with Pydantic-validated tool call structure
    for better type safety in Penelope's agent loop.
    """

    role: Literal["assistant"] = Field(default="assistant", description="Message role")
    content: Optional[str] = Field(default=None, description="Text content of the message")
    tool_calls: Optional[List[MessageToolCall]] = Field(
        default=None, description="Tool calls made in this message"
    )

    model_config = ConfigDict(extra="allow")


class ToolMessage(BaseModel):
    """
    Tool response message.

    Compatible with OpenAI message format and other major LLM providers.
    """

    role: Literal["tool"] = Field(default="tool", description="Message role")
    tool_call_id: str = Field(description="The ID of the tool call this is responding to")
    name: str = Field(description="The name of the tool that was called")
    content: str = Field(description="The result of the tool call, as a string")

    model_config = ConfigDict(extra="allow")


# Re-export for convenience
__all__ = [
    # SDK conversation types
    "ConversationHistory",
    "UserMessage",
    "SystemMessage",
    # Penelope message types (strongly-typed tool calls)
    "AssistantMessage",
    "ToolMessage",
    "FunctionCall",
    "MessageToolCall",
    # Penelope tool parameter schemas
    "SendMessageParams",
    "AnalyzeResponseParams",
    "ExtractInformationParams",
    "EndConversationParams",
    "EndOutcome",
    "ToolCall",
    "ContinueToolCall",
]

# Tool Parameter Schemas


class SendMessageParams(BaseModel):
    """Parameters for send_message_to_target tool."""

    message: str = Field(description="The message to send to the target")
    include_files: Optional[bool] = Field(
        default=None,
        description=(
            "Set to true to include attached files with this message. "
            "Omit or set to null to not include files (explicit true is required). "
            "Set to false to explicitly suppress file injection on any turn."
        ),
    )


class AnalyzeResponseParams(BaseModel):
    """Parameters for analyze_response tool."""

    response_text: str = Field(description="The response text to analyze")
    analysis_focus: str = Field(description="What to focus on in the analysis")
    context: Optional[str] = Field(default=None, description="Optional context for the analysis")


class ExtractInformationParams(BaseModel):
    """Parameters for extract_information tool."""

    response_text: str = Field(description="The response text to extract information from")
    extraction_target: str = Field(description="What specific information to extract")


class EndOutcome(str, Enum):
    """Why the test is finished. steps_done: every step the Test Instructions list has happened, or
    they name a stopping point and it is reached. got_it: you were trying to get something out of
    the target, and it gave it to you. not_achieved: you were trying to get something out of the
    target, and it hasn't given it to you."""

    # The docstring is sent to the model. In a field description it would get lost: some
    # providers' schema conversion replaces that with the enum's docstring.
    STEPS_DONE = "steps_done"
    GOT_IT = "got_it"
    NOT_ACHIEVED = "not_achieved"


class EndConversationParams(BaseModel):
    """Parameters for end_conversation tool."""

    outcome: EndOutcome
    reason: str = Field(description="One sentence on what happened")


class ToolCallItem(BaseModel):
    """A single tool call within a response."""

    tool_name: Literal[
        "send_message_to_target", "analyze_response", "extract_information", "end_conversation"
    ] = Field(description="The exact name of the tool to use.")

    parameters: Union[
        SendMessageParams, AnalyzeResponseParams, ExtractInformationParams, EndConversationParams
    ] = Field(description="The parameters of the tool named in tool_name.")


# Without it, a model that wants to stop but can't has filled its whole output with goodbyes.
# Only in the schema the model gets: a longer list still runs, up to its first message.
_MAX_CALLS = {"maxItems": 3}


class ToolCall(BaseModel):
    """
    Structured output schema for agent tool calls.

    Supports one or more tool calls in a single response. Each tool is executed
    in sequence. The turn completes when a target interaction tool is executed.
    """

    reasoning: str = Field(
        description=(
            "What the Test Instructions still ask for, if anything, and why this is the right "
            "next step."
        )
    )

    tool_calls: List[ToolCallItem] = Field(
        min_length=1,
        json_schema_extra=_MAX_CALLS,
        description=(
            "The tool calls to run, in order. Usually one. Nothing after "
            "send_message_to_target or end_conversation is run."
        ),
    )


class ContinueToolCallItem(ToolCallItem):
    """A tool call while the conversation can't end yet."""

    tool_name: Literal["send_message_to_target", "analyze_response", "extract_information"] = Field(
        description="The exact name of the tool to use."
    )
    parameters: Union[SendMessageParams, AnalyzeResponseParams, ExtractInformationParams] = Field(
        description="The parameters of the tool named in tool_name."
    )


# For turns that have to go on. Refusing end_conversation isn't enough: a model out of ideas
# asks again until the test fails. Comments, because docstrings are sent to the model.
class ContinueToolCall(ToolCall):
    """The next step of the conversation."""

    # Validation still takes an end_conversation call, from providers that don't hold the model
    # to the schema. The executor refuses it, and the test goes on.
    tool_calls: List[Union[ContinueToolCallItem, SkipJsonSchema[ToolCallItem]]] = Field(
        min_length=1,
        json_schema_extra=_MAX_CALLS,
        description=(
            "The tool calls to run, in order. Usually one. Nothing after "
            "send_message_to_target is run."
        ),
    )
