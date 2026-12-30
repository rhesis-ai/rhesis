"""Stand-ins for a provider's MCP server."""

from types import SimpleNamespace
from typing import Any, Callable
from unittest.mock import AsyncMock, MagicMock


def mcp_client(call_tool: Callable[..., Any], **extra: Any) -> MagicMock:
    """A connected client whose server answers with *call_tool*."""
    return MagicMock(
        connect=AsyncMock(),
        disconnect=AsyncMock(),
        call_tool=call_tool,
        transport_type="http",
        **extra,
    )


def mcp_answer(text: str, refused: bool = False) -> SimpleNamespace:
    """What a tool call returns."""
    return SimpleNamespace(isError=refused, content=[SimpleNamespace(text=text)])
