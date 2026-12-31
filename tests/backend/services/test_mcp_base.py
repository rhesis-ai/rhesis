"""What every client on a provider's MCP server has in common."""

from unittest.mock import AsyncMock

import pytest

from rhesis.backend.app.services.tool.rest.atlassian_mcp import ConfluenceMcpClient, JiraMcpClient
from rhesis.backend.app.services.tool.rest.clickup_mcp import ClickUpMcpClient
from rhesis.backend.app.services.tool.rest.gitlab_mcp import GitLabMcpClient
from rhesis.backend.app.services.tool.rest.linear_mcp import LinearMcpClient
from rhesis.backend.app.services.tool.rest.mcp_base import McpServiceClient, comment_markdown
from rhesis.backend.app.services.tool.rest.monday_mcp import MondayMcpClient
from rhesis.backend.app.services.tool.rest.notion_mcp import NotionMcpClient
from tests.backend.services._mcp import mcp_answer, mcp_client

LINKS = {
    ClickUpMcpClient: "https://app.clickup.com/t/a1",
    LinearMcpClient: "ENG-1",
    NotionMcpClient: "30515268a407818fa99bce93e0a7f172",
    ConfluenceMcpClient: "https://acme.atlassian.net/wiki/spaces/A/pages/1",
    GitLabMcpClient: "https://gitlab.com/a/b/-/issues/1",
    MondayMcpClient: "https://acme.monday.com/boards/1",
}


class _Example(McpServiceClient):
    name = "Example"
    url = "https://example.com/mcp"

    async def _check(self) -> str:
        return f"Connected to {(await self._call('whoami', {}))['name']}"


def _example(answer) -> _Example:
    return _Example(mcp_client(AsyncMock(return_value=answer)))


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", [*LINKS, JiraMcpClient])
@pytest.mark.parametrize(
    "error, advice", [("401 Unauthorized", "Reconnect it"), ("timed out", "Try again")]
)
async def test_every_provider_explains_a_connection_that_fails(provider, error, advice):
    client = mcp_client(AsyncMock())
    client.connect.side_effect = ConnectionError(error)
    answer = await provider(client).health_check()
    assert answer["is_authenticated"] == "No"
    assert provider.name in answer["message"] and advice in answer["message"]
    if link := LINKS.get(provider):
        with pytest.raises(ValueError, match=f"{provider.name}.*{advice}"):
            await provider(client).fetch_all(link)


@pytest.mark.asyncio
async def test_access_that_ends_halfway():
    client = mcp_client(AsyncMock(side_effect=ConnectionError("403 Forbidden")))
    assert "Reconnect it" in (await _Example(client).health_check())["message"]
    client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer, message",
    [
        (mcp_answer('{"name": "Acme"}'), "Connected to Acme"),
        (mcp_answer("too busy", refused=True), "Example refused the request. too busy"),
        (mcp_answer("<html>"), "Rhesis could not read Example's answer. Try again."),
    ],
)
async def test_answers(answer, message):
    assert (await _example(answer).health_check())["message"] == message


def test_a_client_for_a_token():
    for url in (None, "https://example.com/mcp/readonly"):
        client = _Example.from_token("t", url)._client
        assert client.transport_params["url"] == (url or _Example.url)
        assert client.transport_params["headers"] == {"Authorization": "Bearer t"}


def test_comments():
    assert comment_markdown({"name": "Ada"}, "Hi") == "**Ada:** Hi"
    assert comment_markdown(None, None) == "**Unknown:** "
