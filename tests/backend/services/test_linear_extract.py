"""Reading a Linear item straight from its MCP server, without a model."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from rhesis.backend.app.services.tool.mcp import operations
from rhesis.backend.app.services.tool.mcp.linear import extract_linear

ISSUE_URL = "https://linear.app/acme/issue/ENG-1/login-fails"


def _client(*answers, is_error=False):
    client = MagicMock(connect=AsyncMock(), disconnect=AsyncMock(), call_tool=AsyncMock())
    client.call_tool.side_effect = [
        SimpleNamespace(isError=is_error, content=[SimpleNamespace(text=yaml.safe_dump(answer))])
        for answer in answers
    ]
    return client


def _requested(client, call=0) -> dict:
    return client.call_tool.await_args_list[call].args[1]


def _comment(body: str, **extra) -> dict:
    return {"id": body, "body": body, "author": {"name": "Ada"}, **extra}


@pytest.mark.asyncio
async def test_issue_with_comments_and_replies():
    issue = {
        "id": "1",
        "title": "Login fails",
        "description": "Steps:\n\n* open the page",
        "url": ISSUE_URL,
        "comments": [_comment("Seen it", replies=[_comment("Me too")]), _comment("Fixed")],
    }
    client = _client({"entities": [issue]})
    (source,) = await extract_linear(client, f"{ISSUE_URL}?x=1#comment-2")

    assert _requested(client)["entities"] == [{"type": "Issue", "id": ISSUE_URL}]
    assert (source.id, source.title, source.url) == ("1", "Login fails", ISSUE_URL)
    assert source.content == (
        "# Login fails\n\nSteps:\n\n* open the page\n\n## Comments\n\n"
        "**Ada:** Seen it\n\n**Ada:** Me too\n\n**Ada:** Fixed"
    )
    client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_issue_without_text():
    client = _client({"entities": [{"id": "1", "title": 42, "description": None, "comments": []}]})
    (source,) = await extract_linear(client, "ENG-1")
    assert (source.title, source.content) == ("42", "# 42")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("link", "entity_type", "entity"),
    [
        ("project/x-1", "Project", {"name": "T", "description": "Short", "content": "Long"}),
        ("document/x-1", "Document", {"title": "T", "body": "Short\n\nLong"}),
    ],
)
async def test_projects_and_documents(link, entity_type, entity):
    client = _client({"entities": [{"id": "1", **entity}]})
    (source,) = await extract_linear(client, f"https://linear.app/acme/{link}")
    assert _requested(client)["entities"][0]["type"] == entity_type
    assert source.content == "# T\n\nShort\n\nLong"


@pytest.mark.asyncio
async def test_a_long_list_of_comments_is_read_to_the_end():
    def page(body, has_more):
        listing = {"page": {"hasMore": has_more}, "items": [_comment(body)]}
        return {"entities": [{"id": "1", "title": "T", "comments": listing}]}

    client = _client(page("one", True), page("two", False))
    (source,) = await extract_linear(client, "ENG-1")
    assert _requested(client, 1)["selectByType"]["Issue"]["comments"]["offset"] == 1
    assert source.content.endswith("**Ada:** one\n\n**Ada:** two")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "link",
    [
        "https://example.com/acme/issue/ENG-1",
        "https://linear.app/acme/team/ENG/active",
        "https://linear.app/",
        "login fails",
    ],
)
async def test_other_links_are_refused_without_asking_linear(link):
    client = _client()
    with pytest.raises(ValueError, match="issue, project or document"):
        await extract_linear(client, link)
    client.connect.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("is_error", "message"), [(False, "no issue at this link"), (True, "could not return")]
)
async def test_nothing_returned_is_an_error(is_error, message):
    client = _client({"entities": []}, is_error=is_error)
    with pytest.raises(ValueError, match=message):
        await extract_linear(client, "ENG-1")
    client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_linear_imports_never_reach_a_model():
    client = _client({"entities": [{"id": "1", "title": "T", "description": "Text"}]})
    with (
        patch.object(operations, "_resolve_tool_client", return_value=(client, "linear", None)),
        patch.object(operations, "_run_mcp_agent", AsyncMock()) as agent,
    ):
        (source,) = await operations.mcp_extract("tool", "ENG-1", "org", "user")
    assert source.content == "# T\n\nText"
    agent.assert_not_awaited()
