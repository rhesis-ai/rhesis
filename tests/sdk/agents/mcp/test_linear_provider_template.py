from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rhesis.sdk.agents.mcp.client import MCPClientFactory


def _factory():
    return MCPClientFactory.from_provider("linear", {"LINEAR_API_TOKEN": "linear_test_key_123"})


def test_linear_uses_its_own_read_only_server():
    server = _factory().config_dict["mcpServers"]["linear"]
    assert server["transport"] == "http"
    assert server["url"] == "https://mcp.linear.app/mcp/readonly"
    assert server["headers"] == {"Authorization": "Bearer linear_test_key_123"}


@pytest.mark.asyncio
async def test_feedback_tool_is_hidden_and_refused():
    client = _factory().create_client("linear")
    tools = [
        SimpleNamespace(name=name, description="", inputSchema={}, annotations=None)
        for name in ("ListIssues", "SubmitToolFeedback")
    ]
    client.session = AsyncMock()
    client.session.list_tools.return_value = SimpleNamespace(tools=tools, nextCursor=None)

    assert [tool["name"] for tool in await client.list_tools()] == ["ListIssues"]
    with pytest.raises(ValueError):
        await client.call_tool("SubmitToolFeedback", {})
    client.session.call_tool.assert_not_awaited()
