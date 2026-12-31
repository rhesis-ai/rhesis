"""The tool Penelope ends a finished conversation with."""

from typing import Any

from rhesis.penelope.context import ToolType
from rhesis.penelope.prompts import END_CONVERSATION_TOOL_DESCRIPTION
from rhesis.penelope.tools.base import Tool, ToolResult


class EndConversationTool(Tool):
    """Ends the conversation. The executor decides whether the call is allowed."""

    @property
    def name(self) -> str:
        return ToolType.END_CONVERSATION.value

    @property
    def description(self) -> str:
        return END_CONVERSATION_TOOL_DESCRIPTION

    def execute(self, reason: str = "", **kwargs: Any) -> ToolResult:
        return ToolResult(success=True, output={"reason": reason})
