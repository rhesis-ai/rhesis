"""Reading Notion pages over a connection approved on Notion's page."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.services.tool.rest import notion_mcp
from rhesis.backend.app.services.tool.rest.config import build_client
from rhesis.backend.app.services.tool.rest.notion import NotionRestClient
from rhesis.backend.app.services.tool.rest.notion_markdown import to_markdown
from rhesis.backend.app.services.tool.rest.notion_mcp import NotionMcpClient
from rhesis.sdk.agents.mcp import MCPClientFactory

PAGE = "30515268a407818fa99bce93e0a7f172"
CHILD = "40515268a407818fa99bce93e0a7f172"
OTHER = "50515268a407818fa99bce93e0a7f172"


def _page(title: str, content: str | None, **extra) -> dict:
    body = f"<content>\n{content}\n</content>" if content is not None else ""
    text = f'Here is the result\n<page url="x">\n<properties>\n</properties>\n{body}\n</page>'
    return {"metadata": {"type": "page"}, "title": title, "text": text, **extra}


def _subpage(page_id: str) -> str:
    return f'<page url="https://app.notion.com/p/{page_id}">\nChild\n</page>'


@pytest.fixture
def notion(monkeypatch):
    """Notion's server: page id to answer; an unknown page is refused."""
    pages: dict[str, dict] = {}

    async def call_tool(tool, arguments):
        if tool == "notion-get-self":
            answer = {"user": {"name": "Ada"}, "workspace": {"name": "Acme"}}
        else:
            answer = pages.get(arguments["id"].replace("-", ""))
        text = json.dumps(answer or {"code": "object_not_found"})
        return SimpleNamespace(isError=answer is None, content=[SimpleNamespace(text=text)])

    client = MagicMock(connect=AsyncMock(), disconnect=AsyncMock(), call_tool=call_tool)
    factory = MagicMock()
    factory.from_provider.return_value.create_client.return_value = client
    monkeypatch.setattr(notion_mcp, "MCPClientFactory", factory)
    return SimpleNamespace(pages=pages, client=client)


@pytest.mark.asyncio
async def test_a_page_is_read_without_its_details(notion):
    notion.pages[PAGE] = _page("Refunds", "Within <b>14 days</b>.")
    (source,) = await NotionMcpClient("t").fetch_all(f"https://app.notion.com/p/Refunds-{PAGE}")
    assert (source.title, source.content) == ("Refunds", "Within **14 days**.")
    assert source.url == f"https://www.notion.so/{PAGE}"
    notion.client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_an_empty_page(notion):
    notion.pages[PAGE] = _page("", None)
    (source,) = await NotionMcpClient("t").fetch_all(PAGE)
    assert (source.title, source.content) == ("Untitled", "")


@pytest.mark.asyncio
async def test_subpages_are_read_once_and_only_when_asked_for(notion):
    notion.pages[PAGE] = _page("Parent", _subpage(CHILD))
    notion.pages[CHILD] = _page("Child", _subpage(PAGE))
    client = NotionMcpClient("t")
    assert [s.title for s in await client.fetch_all(PAGE)] == ["Parent"]
    sources = await client.fetch_all(PAGE, include_children=True)
    assert [s.title for s in sources] == ["Parent", "Child"]


@pytest.mark.asyncio
async def test_what_is_left_out_is_listed_with_the_reason(notion):
    database = (
        f'<database url="https://app.notion.com/p/{OTHER}" inline="true">\nCases\n</database>'
    )
    notion.pages[PAGE] = _page("Parent", f"{_subpage(CHILD)}\n{database}")  # CHILD can't be opened
    client = NotionMcpClient("t")

    (source,) = await client.fetch_all(PAGE)
    assert [(s.title, s.reason) for s in source.skipped] == [
        ("Cases", "Databases are not imported.")
    ]
    (source,) = await client.fetch_all(PAGE, include_children=True)
    child, _ = source.skipped
    assert (child.title, child.url) == ("Child", f"https://www.notion.so/{CHILD}")
    assert "cannot open it" in child.reason

    notion.pages[CHILD] = _page("Child", "Text", truncated=True)
    (source,) = await client.fetch_all(PAGE, include_children=True)
    assert "too long" in source.skipped[0].reason


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["page", "metadata"])
async def test_a_page_with_a_part_missing_is_refused(notion, where):
    page = _page("Long", "Text")
    (page if where == "page" else page["metadata"])["truncated"] = True
    notion.pages[PAGE] = page
    with pytest.raises(UserFacingValueError, match="too long"):
        await NotionMcpClient("t").fetch_all(PAGE)


@pytest.mark.asyncio
async def test_a_database_and_an_unknown_page_are_refused(notion):
    notion.pages[PAGE] = {"metadata": {"type": "database"}, "title": "Docs", "text": ""}
    with pytest.raises(ValueError, match="leads to a Notion database"):
        await NotionMcpClient("t").fetch_all(PAGE)
    with pytest.raises(ValueError, match="no page at this link"):
        await NotionMcpClient("t").fetch_all(OTHER)


@pytest.mark.asyncio
async def test_refused_access_says_to_reconnect(notion):
    assert (await NotionMcpClient("t").health_check())["message"] == "Connected as Ada"
    notion.client.connect.side_effect = ConnectionError("401 Unauthorized")
    with pytest.raises(UserFacingValueError, match="reconnect it"):
        await NotionMcpClient("t").fetch_all(PAGE)
    assert (await NotionMcpClient("t").health_check())["is_authenticated"] == "No"
    assert notion.client.disconnect.await_count == 3


def test_each_kind_of_token_goes_to_its_own_server():
    assert isinstance(build_client("notion", {"NOTION_ACCESS_TOKEN": "t"}), NotionMcpClient)
    assert isinstance(build_client("notion", {"NOTION_TOKEN": "t"}), NotionRestClient)

    client = MCPClientFactory.from_provider("notion", {"NOTION_ACCESS_TOKEN": "t"}).create_client(
        "notion"
    )
    assert client.transport_params["url"] == "https://mcp.notion.com/mcp"
    assert client.included_tools == {"notion-search", "notion-fetch", "notion-get-self"}


@pytest.mark.parametrize(
    ("notion_text", "markdown"),
    [
        ("<b>MCP: </b>A <i>way</i><s>!</s>", "**MCP:** A *way*~~!~~"),
        ("one<br />two <span color=\"red\"><u>x</u></span>", "one\ntwo x"),
        ("a\\_b \\[c\\] &amp; \\<b>", "a_b [c] & <b>"),
        ("<code>a\\_b <b>|</b></code>", "`a\\_b <b>|</b>`"),
        ("```html\n<p>\\_</p>\n\n\n\n```", "```html\n<p>\\_</p>\n\n\n\n```"),
        ("Ada wrote List<String> and <div>", "Ada wrote List<String> and <div>"),
        # Not the address: it contains the person's email.
        ('<mention url="user://1/ada@acme.com">Ada</mention>', "Ada"),
        (_subpage(CHILD), f"[Child](https://app.notion.com/p/{CHILD})"),
        ('<database data-source-url="https://a.com/1" url="https://a.com/2">Docs</database>',
         "[Docs](https://a.com/2)"),
        ('<image source="notion-file-block://1" name="a.png">Plan</image>', "Plan"),
        ('<image source="https://a.com/b.png" />', "https://a.com/b.png"),
        ('<unknown url="https://n.com/1" alt="x" />', "[Embedded item](https://n.com/1)"),
        ('<link-preview url="https://n.com" source="https://g.com" />', "https://g.com"),
        ('<date start="2026-01-02" start-time="10:00" end="2026-01-03" />',
         "2026-01-02 10:00 to 2026-01-03"),
        ('<toggle heading="h2">\nTitle\n\nHidden\n</toggle>', "## Title\n\nHidden"),
        ('<callout icon="!">\nNote\n\n- one\n</callout>', "Note\n\n- one"),
        ("<quote>\nOne\n\nTwo\n</quote>", "> One\n>\n> Two"),
        ('<todo checked="true">\nDone\n</todo>', "- [x] Done"),
        ("<h3>\nTitle\n</h3>", "### Title"),
    ],
)  # fmt: skip
def test_tags_become_markdown(notion_text, markdown):
    assert to_markdown(notion_text) == markdown


def test_nested_lists_keep_their_levels():
    text = (
        "- top\n  <ul>\n  <li>\n  one\n\n  ```sh\n  run\n  ```\n  </li>\n  <li>\n  two\n\n"
        "  <ol>\n  <li>\n  deep\n  </li>\n  </ol>\n  </li>\n  </ul>\n- last"
    )
    assert to_markdown(text) == (
        "- top\n  - one\n    ```sh\n    run\n    ```\n  - two\n    1. deep\n- last"
    )


def test_tables():
    rows = "<tr>\n<td>\n<b>Plan</b>\n</td>\n<td>\na|b\nc\n</td>\n</tr>"
    styled = (
        f'<table header-row="true">\n<colgroup>\n<col />\n</colgroup>\n{rows}\n{rows}\n</table>'
    )
    row = "| **Plan** | a\\|b<br>c |"
    assert to_markdown(styled) == f"{row}\n| --- | --- |\n{row}"
    assert to_markdown(f"<table>\n{rows}\n</table>") == f"|  |  |\n| --- | --- |\n{row}"
    plain = "| a \\| b | c |\n| --- | --- |"
    assert to_markdown(plain) == plain


def test_unclosed_tags_do_not_slow_down_or_lose_text():
    text = "<li>" * 5000 + "word " * 20000
    assert to_markdown(text).count("word") == 20000
