"""Tests for the Notion REST source — NotionRestClient."""

from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest

from rhesis.backend.app.services.tool.rest.notion import NotionRestClient

NOTION = "rhesis.backend.app.services.tool.rest.notion"
PAGE_ID = "30515268-a407-818f-a99b-ce93e0a7f172"


@pytest.mark.unit
class TestExtractPageId:
    """Test _extract_page_id URL/ID normalization and validation."""

    def test_raw_32_char_id(self):
        raw = "30515268a407818fa99bce93e0a7f172"
        assert (
            NotionRestClient._extract_page_id(raw)
            == "30515268-a407-818f-a99b-ce93e0a7f172"
        )

    def test_already_dashed_uuid(self):
        uuid_str = "30515268-a407-818f-a99b-ce93e0a7f172"
        assert NotionRestClient._extract_page_id(uuid_str) == uuid_str

    def test_full_notion_url(self):
        url = "https://www.notion.so/Page-Title-30515268a407818fa99bce93e0a7f172"
        assert (
            NotionRestClient._extract_page_id(url)
            == "30515268-a407-818f-a99b-ce93e0a7f172"
        )

    def test_url_with_query_string(self):
        url = "https://www.notion.so/My-Page-30515268a407818fa99bce93e0a7f172?pvs=4"
        assert (
            NotionRestClient._extract_page_id(url)
            == "30515268-a407-818f-a99b-ce93e0a7f172"
        )

    @pytest.mark.parametrize(
        "url",
        [
            "https://app.notion.com/p/30515268a407818fa99bce93e0a7f172",
            "https://app.notion.com/p/acme/My-Page-30515268a407818fa99bce93e0a7f172?source=copy_link",
            "https://acme.notion.site/My-Page-30515268a407818fa99bce93e0a7f172",
            # A link to a block ends in the block's id.
            "https://app.notion.com/p/30515268a407818fa99bce93e0a7f172#0123456789abcdef0123456789abcdef",
        ],
    )
    def test_current_notion_links(self, url):
        assert NotionRestClient._extract_page_id(url) == PAGE_ID

    @pytest.mark.parametrize(
        "url",
        [
            "https://github.com/owner/repo",
            "https://notion.com.example.org/p/30515268a407818fa99bce93e0a7f172",
            "https://notnotion.site/My-Page-30515268a407818fa99bce93e0a7f172",
        ],
    )
    def test_non_notion_url_raises(self, url):
        with pytest.raises(ValueError, match="Expected a Notion URL"):
            NotionRestClient._extract_page_id(url)

    def test_invalid_id_raises(self):
        with pytest.raises(ValueError, match="Could not extract a Notion page ID"):
            NotionRestClient._extract_page_id("not-a-valid-id")


@pytest.mark.unit
class TestBlocksToMarkdown:
    """Test _blocks_to_markdown rendering."""

    def _block(self, block_type, text, **extra):
        return {"type": block_type, block_type: {"rich_text": _rt(text), **extra}}

    def test_headings_and_paragraph(self):
        client = NotionRestClient(token="t")
        blocks = [
            self._block("heading_1", "Title"),
            self._block("heading_2", "Sub"),
            self._block("paragraph", "Body text"),
        ]
        md = client._blocks_to_markdown(blocks)
        assert "# Title" in md
        assert "## Sub" in md
        assert "Body text" in md

    def test_list_items_and_quote(self):
        client = NotionRestClient(token="t")
        blocks = [
            self._block("bulleted_list_item", "item a"),
            self._block("numbered_list_item", "item b"),
            self._block("quote", "wise words"),
        ]
        md = client._blocks_to_markdown(blocks)
        assert "- item a" in md
        assert "1. item b" in md
        assert "> wise words" in md

    def test_code_block_with_language(self):
        client = NotionRestClient(token="t")
        block = {"type": "code", "code": {"rich_text": _rt("print(1)"), "language": "python"}}
        md = client._blocks_to_markdown([block])
        assert "```python" in md
        assert "print(1)" in md

    def test_divider(self):
        client = NotionRestClient(token="t")
        md = client._blocks_to_markdown([{"type": "divider", "divider": {}}])
        assert md == "---"

    def test_nested_children_are_indented(self):
        client = NotionRestClient(token="t")
        parent = self._block("bulleted_list_item", "parent")
        parent["_children"] = [self._block("bulleted_list_item", "child")]
        md = client._blocks_to_markdown([parent])
        assert "- parent" in md
        assert "  - child" in md

    def test_empty_blocks_skipped(self):
        client = NotionRestClient(token="t")
        md = client._blocks_to_markdown([self._block("paragraph", "")])
        assert md == ""


@pytest.mark.unit
@pytest.mark.asyncio
class TestNotionHealthCheck:
    """Test health_check credential verification."""

    async def test_authenticated(self):
        client = NotionRestClient(token="t")
        resp = Mock(spec=httpx.Response)
        resp.status_code = 200
        resp.json.return_value = {"name": "My Bot"}
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock, return_value=resp):
            result = await client.health_check()
        assert result["is_authenticated"] == "Yes"
        assert "My Bot" in result["message"]

    async def test_unauthenticated(self):
        client = NotionRestClient(token="bad")
        resp = Mock(spec=httpx.Response)
        resp.status_code = 401
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock, return_value=resp):
            result = await client.health_check()
        assert result["is_authenticated"] == "No"
        assert "401" in result["message"]


@pytest.mark.unit
@pytest.mark.asyncio
class TestNotionRequestBlocks:
    """Test _request_blocks HTTP status mapping."""

    async def _run(self, status_code):
        client = NotionRestClient(token="t")
        resp = Mock(spec=httpx.Response)
        resp.status_code = status_code
        async with httpx.AsyncClient() as http:
            with patch.object(http, "get", new_callable=AsyncMock, return_value=resp):
                return await client._request_blocks(http, "block-id")

    async def test_404_raises_not_found(self):
        with pytest.raises(ValueError, match="not found or not accessible"):
            await self._run(404)

    async def test_401_raises_invalid_token(self):
        with pytest.raises(ValueError, match="Invalid Notion token"):
            await self._run(401)

    async def test_403_raises_access_denied(self):
        with pytest.raises(ValueError, match="Access denied"):
            await self._run(403)


@pytest.mark.unit
@pytest.mark.asyncio
class TestNotionFetch:
    """Test fetch / fetch_all end-to-end with a mocked HTTP client."""

    async def test_fetch_returns_markdown(self):
        page_id = "30515268-a407-818f-a99b-ce93e0a7f172"

        async def fake_get(self_client, url, *args, **kwargs):
            resp = Mock(spec=httpx.Response)
            resp.status_code = 200
            if "/pages/" in url:
                resp.json.return_value = {
                    "properties": {"title": {"title": _rt("My Page")}}
                }
            else:  # /blocks/{id}/children
                resp.json.return_value = {
                    "results": [
                        {"type": "heading_1", "heading_1": {"rich_text": _rt("Hello")}},
                        {"type": "paragraph", "paragraph": {"rich_text": _rt("World")}},
                    ],
                    "has_more": False,
                }
            return resp

        client = NotionRestClient(token="t")
        with patch("httpx.AsyncClient.get", new=fake_get):
            text = await client.fetch(page_id)

        assert "# Hello" in text
        assert "World" in text

    async def test_fetch_all_collects_subpages(self):
        async def fake_get(self_client, url, *args, **kwargs):
            resp = Mock(spec=httpx.Response)
            resp.status_code = 200
            if "/pages/" in url:
                resp.json.return_value = {
                    "properties": {"title": {"title": _rt("Parent")}}
                }
            elif "/blocks/parentid/children" in url or "parent" in url.lower():
                resp.json.return_value = {
                    "results": [
                        {
                            "type": "child_page",
                            "id": "childid",
                            "child_page": {"title": "Child"},
                        }
                    ],
                    "has_more": False,
                }
            else:  # child blocks
                resp.json.return_value = {
                    "results": [
                        {"type": "paragraph", "paragraph": {"rich_text": _rt("sub")}}
                    ],
                    "has_more": False,
                }
            return resp

        client = NotionRestClient(token="t")
        # _extract_page_id normalizes; use a value whose dashed form contains "parentid" loosely
        with patch.object(client, "_extract_page_id", return_value="parentid"):
            with patch("httpx.AsyncClient.get", new=fake_get):
                docs = await client.fetch_all("parentid", include_children=True)

        assert len(docs) == 2
        assert docs[0].title == "Parent"
        assert docs[1].id == "childid"


class FakeNotion:
    """Notion's two read endpoints, answered from dicts over a mocked transport."""

    def __init__(self):
        self.blocks = {}
        self.properties = {}
        self.databases = []
        # (status, Retry-After) to answer the next requests with, None for a normal answer
        self.limits = []

    def __call__(self, request):
        limit = self.limits.pop(0) if self.limits else None
        if limit:
            return httpx.Response(limit[0], headers={"Retry-After": limit[1]})
        kind, item_id = request.url.path.split("/")[2:4]
        if kind == "pages" and item_id in self.databases:
            message = f"Provided ID {item_id} is a database, not a page."
            return httpx.Response(400, json={"code": "validation_error", "message": message})
        if kind == "pages":
            return httpx.Response(200, json={"properties": self.properties.get(item_id, {})})
        return httpx.Response(200, json={"results": self.blocks[item_id], "has_more": False})


@pytest.fixture
def notion():
    fake = FakeNotion()
    real_client = httpx.AsyncClient

    def client(**kwargs):
        return real_client(transport=httpx.MockTransport(fake), **kwargs)

    with (
        patch(f"{NOTION}.httpx.AsyncClient", side_effect=client),
        patch(f"{NOTION}.asyncio.sleep", new_callable=AsyncMock) as fake.sleep,
    ):
        yield fake


@pytest.mark.unit
@pytest.mark.asyncio
class TestNotionPageTitle:
    async def test_title_column_of_a_database_row(self, notion):
        """A row's title property is keyed by the column's own name."""
        notion.properties[PAGE_ID] = {
            "Done": {"id": "a%3Ab", "type": "checkbox", "checkbox": False},
            "Ticket": {"id": "title", "type": "title", "title": _rt("Double charge")},
        }
        notion.blocks[PAGE_ID] = []

        docs = await NotionRestClient(token="t").fetch_all(PAGE_ID)

        assert docs[0].title == "Double charge"

    async def test_link_to_a_database_is_refused(self, notion):
        """Its blocks come back as an empty list, so it would be saved as an empty page."""
        notion.databases = [PAGE_ID]
        notion.blocks[PAGE_ID] = []

        with pytest.raises(ValueError, match="leads to a Notion database"):
            await NotionRestClient(token="t").fetch_all(PAGE_ID)


@pytest.mark.unit
@pytest.mark.asyncio
class TestNotionNestedSubpages:
    async def test_subpages_in_a_toggle_and_a_column(self, notion):
        notion.blocks = {
            PAGE_ID: [_block("toggle", "toggle"), _block("column_list", "columns")],
            "toggle": [_block("child_page", "in-toggle", title="Exceptions")],
            "columns": [_block("column", "column")],
            "column": [_block("child_page", "in-column", title="Contacts")],
            "in-toggle": [],
            "in-column": [],
        }

        docs = await NotionRestClient(token="t").fetch_all(PAGE_ID, include_children=True)

        assert [doc.id for doc in docs] == [PAGE_ID, "in-toggle", "in-column"]

    async def test_a_page_shown_twice_is_fetched_once(self, notion):
        """A synced block can show a subpage again inside that subpage."""
        notion.blocks = {
            PAGE_ID: [_block("child_page", "child", title="Child")],
            "child": [_block("synced_block", "copy")],
            "copy": [_block("child_page", "child", title="Child")],
        }

        docs = await NotionRestClient(token="t").fetch_all(PAGE_ID, include_children=True)

        assert [doc.id for doc in docs] == [PAGE_ID, "child"]


@pytest.mark.unit
@pytest.mark.asyncio
class TestNotionRateLimit:
    @pytest.mark.parametrize(
        "status, retry_after, wait", [(429, "7", 7), (529, "7", 7), (429, "", 60)]
    )
    async def test_waits_as_long_as_notion_asks(self, notion, status, retry_after, wait):
        notion.blocks[PAGE_ID] = [{"type": "paragraph", "paragraph": {"rich_text": _rt("Body")}}]
        notion.limits = [(status, retry_after)]

        docs = await NotionRestClient(token="t").fetch_all(PAGE_ID)

        notion.sleep.assert_awaited_once_with(wait)
        assert docs[0].content == "Body"

    @pytest.mark.parametrize("answered", [0, 1, 2], ids=["title", "blocks", "subpage"])
    async def test_gives_up_after_two_minutes(self, notion, answered):
        """Rather than save a page without its title, or leave out a subpage."""
        notion.blocks = {PAGE_ID: [_block("child_page", "child", title="Child")], "child": []}
        notion.limits = [None] * answered + [(429, "60")] * 3

        with pytest.raises(ValueError, match="limiting requests"):
            await NotionRestClient(token="t").fetch_all(PAGE_ID, include_children=True)

        assert sum(call.args[0] for call in notion.sleep.await_args_list) == 120


def _block(block_type, block_id, **content):
    """Build a Notion block that has children."""
    return {
        "id": block_id,
        "type": block_type,
        "has_children": True,
        block_type: content,
    }


def _rt(text):
    """Build a Notion rich_text array containing one plain-text run."""
    return [{"plain_text": text}] if text else []
