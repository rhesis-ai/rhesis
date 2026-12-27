"""Notion REST API source for deterministic page content extraction."""

import asyncio
import logging
import re
from itertools import groupby
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urlparse

import httpx

from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.services.tool.rest.schemas import FetchedSource, SkippedItem

logger = logging.getLogger(__name__)

_NOTION_API = "https://api.notion.com/v1"
_NOTION_VERSION = "2022-06-28"
_NOTION_DOMAINS = ("notion.so", "notion.com", "notion.site")

# Rate limited and overloaded: Notion asks clients to wait, then try again.
_WAIT_STATUSES = (429, 529)
# For one import in total, because the web app gives up on it after 300 seconds.
_MAX_WAIT_SECONDS = 120

_LIST_ITEMS = ("bulleted_list_item", "numbered_list_item", "to_do")

# Blocks made of an address and a caption.
_LINK_BLOCKS = ("bookmark", "embed", "link_preview", "image", "video", "pdf", "file", "audio")


def _retry_after_seconds(response: httpx.Response) -> int:
    """How long Notion asks to wait, or its full one-minute window if it doesn't say."""
    value = response.headers.get("Retry-After", "")
    return max(int(value), 1) if value.isdigit() else 60


def _plain_text(rich_text: Iterable[Dict[str, Any]]) -> str:
    return "".join(part.get("plain_text", "") for part in rich_text)


def _markdown_link(text: str, url: str) -> str:
    """A Markdown link, or the bare address if the text adds nothing to it."""
    if not text or text == url:
        return url
    # A bookmark can have another kind of address, such as "slack://...". Only these become links.
    if not url.lower().startswith(("http://", "https://", "mailto:", "tel:")):
        return f"{text} ({url})"
    return f"[{text}]({url})"


def _page_url(page_id: str) -> str:
    return f"https://www.notion.so/{page_id.replace('-', '')}"


def _skipped(child: Dict[str, str], reason: str) -> SkippedItem:
    return SkippedItem(title=child["title"], reason=reason, url=_page_url(child["id"]))


class NotionRestClient:
    """Fetches Notion page content directly via the REST API.

    Uses the Notion API to retrieve page blocks and convert them to
    plain markdown. Handles pagination and nested blocks automatically.
    """

    def __init__(self, token: str):
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": _NOTION_VERSION,
        }
        self._wait_left = _MAX_WAIT_SECONDS

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Verify credentials by calling GET /v1/users/me."""
        async with httpx.AsyncClient() as client:
            resp = await client.get("https://api.notion.com/v1/users/me", headers=self._headers)
        if resp.status_code == 200:
            data = resp.json()
            bot_owner = data.get("bot", {}).get("owner", {}).get("user", {})
            name = data.get("name") or bot_owner.get("name", "")
            return {"is_authenticated": "Yes", "message": f"Connected as {name}"}
        return {"is_authenticated": "No", "message": f"Authentication failed: {resp.status_code}"}

    async def fetch(self, page_id_or_url: str) -> str:
        """Fetch a single Notion page as markdown text.

        Args:
            page_id_or_url: Notion page ID (raw or UUID) or full Notion URL.

        Returns:
            Page content as markdown string.
        """
        docs = await self.fetch_all(page_id_or_url, include_children=False)
        return docs[0].content if docs else ""

    async def fetch_all(
        self,
        page_id_or_url: str,
        include_children: bool = False,
    ) -> List[FetchedSource]:
        """Fetch a Notion page and optionally its subpages.

        Args:
            page_id_or_url: Notion page ID (raw or UUID) or full Notion URL.
            include_children: When True, each child page is fetched
                separately and returned as an additional FetchedSource.

        Returns:
            List of FetchedSource — the first entry is always the
            requested page; subsequent entries are subpages (if any).
        """
        page_id = self._extract_page_id(page_id_or_url)
        async with httpx.AsyncClient(headers=self._headers, timeout=30) as client:
            return await self._fetch_page(client, page_id, include_children, seen={page_id})

    async def _fetch_page(
        self,
        client: httpx.AsyncClient,
        page_id: str,
        include_children: bool,
        seen: Set[str],
    ) -> List[FetchedSource]:
        """Fetch one page and recurse into subpages if requested."""
        title = await self._fetch_page_title(client, page_id)
        content_blocks, children = await self._fetch_page_blocks(client, page_id)
        content = self._blocks_to_markdown(content_blocks)

        page = FetchedSource(id=page_id, title=title, content=content, url=_page_url(page_id))
        docs = [page]

        for child in children:
            # A synced block can show a subpage again, even inside that subpage.
            if child["id"] in seen:
                continue
            seen.add(child["id"])
            if child["type"] == "child_database":
                page.skipped.append(_skipped(child, "Databases are not imported."))
            elif include_children:
                try:
                    sub_docs = await self._fetch_page(
                        client, child["id"], include_children=True, seen=seen
                    )
                    docs.extend(sub_docs)
                except Exception as e:
                    logger.warning("Skipping subpage '%s' (%s): %s", child["title"], child["id"], e)
                    readable = isinstance(e, UserFacingValueError)
                    reason = e.message if readable else "Notion did not send it."
                    page.skipped.append(_skipped(child, reason))

        return docs

    async def _fetch_page_title(self, client: httpx.AsyncClient, page_id: str) -> str:
        """Fetch the title of a Notion page from its properties."""
        try:
            response = await self._get(client, f"{_NOTION_API}/pages/{page_id}")
            # A database's blocks come back as an empty list, so only this message gives it away.
            if response.status_code == 400 and "is a database" in response.json()["message"]:
                raise UserFacingValueError(
                    "This link leads to a Notion database, and only pages can be imported. "
                    "Open a page in the database and paste its link instead."
                )
            if response.status_code != 200:
                return "Untitled"
            data = response.json()
            props = data.get("properties", {})
            # A database row's title is keyed by its column's name, so find it by its content.
            title_items = next((prop["title"] for prop in props.values() if "title" in prop), [])
            return _plain_text(title_items) or "Untitled"
        except UserFacingValueError:
            raise
        except Exception:
            return "Untitled"

    async def _fetch_page_blocks(
        self,
        client: httpx.AsyncClient,
        block_id: str,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
        """Fetch all content blocks and collect references to subpages and databases.

        Returns:
            Tuple of (content_blocks, children).
            content_blocks: blocks that form the page body (recursively populated).
            children: list of {"id": ..., "type": ..., "title": ...} for subpages and databases.
        """
        content_blocks: List[Dict[str, Any]] = []
        children: List[Dict[str, str]] = []
        cursor: Optional[str] = None

        while True:
            data = await self._request_blocks(client, block_id, cursor)

            for block in data.get("results", []):
                block_type = block.get("type")
                if block_type in ("child_page", "child_database"):
                    # Subpages are separate documents — don't embed their content
                    children.append(
                        {
                            "id": block["id"],
                            "type": block_type,
                            "title": block.get(block_type, {}).get("title") or "Untitled",
                        }
                    )
                else:
                    content_blocks.append(block)
                    if block.get("has_children"):
                        sub_blocks, below = await self._fetch_page_blocks(client, block["id"])
                        block["_children"] = sub_blocks
                        children.extend(below)

            if not data.get("has_more"):
                break
            cursor = data.get("next_cursor")

        return content_blocks, children

    async def _get(
        self,
        client: httpx.AsyncClient,
        url: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> httpx.Response:
        """GET, waiting as long as Notion asks to when it limits requests."""
        while True:
            response = await client.get(url, params=params)
            if response.status_code not in _WAIT_STATUSES:
                return response
            wait = _retry_after_seconds(response)
            if wait > self._wait_left:
                raise UserFacingValueError(
                    "Notion is limiting requests right now. Try the import again in a few minutes."
                )
            self._wait_left -= wait
            logger.info("Notion limits requests, waiting %d seconds", wait)
            await asyncio.sleep(wait)

    async def _request_blocks(
        self,
        client: httpx.AsyncClient,
        block_id: str,
        cursor: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Single API call to fetch one page of blocks with error handling."""
        params: Dict[str, Any] = {"page_size": 100}
        if cursor:
            params["start_cursor"] = cursor

        response = await self._get(client, f"{_NOTION_API}/blocks/{block_id}/children", params)

        if response.status_code == 404:
            raise UserFacingValueError(
                "Notion page not found or not accessible. "
                "Make sure you have shared the page with your Notion integration: "
                "open the page in Notion → ··· menu → Connections → Add connections."
            )
        if response.status_code == 401:
            raise UserFacingValueError(
                "Invalid Notion token. Please check your NOTION_TOKEN credentials."
            )
        if response.status_code == 403:
            raise UserFacingValueError(
                "Access denied to this Notion page. "
                "Share the page with your integration before importing."
            )

        response.raise_for_status()
        return response.json()

    @staticmethod
    def _extract_page_id(input: str) -> str:
        """Normalize a Notion page ID or URL to UUID format with dashes.

        Accepts:
        - Full Notion URL: https://app.notion.com/p/30515268a407818fa99bce93e0a7f172
        - Older Notion URL: https://www.notion.so/Page-Title-30515268a407818fa99bce93e0a7f172
        - Raw 32-char ID:  30515268a407818fa99bce93e0a7f172
        - UUID format:     30515268-a407-818f-a99b-ce93e0a7f172

        Raises:
            ValueError: If the input is a non-Notion URL or does not contain a valid page ID.
        """
        if input.startswith("http"):
            url = urlparse(input)
            host = url.hostname or ""
            if not any(host == d or host.endswith(f".{d}") for d in _NOTION_DOMAINS):
                raise ValueError(
                    f"Expected a Notion URL ({', '.join(_NOTION_DOMAINS)}) but got: {input!r}. "
                    "Make sure you selected the correct tool for this URL."
                )
            last_segment = url.path.rstrip("/").split("/")[-1]
            raw = re.sub(r"[^a-f0-9]", "", last_segment.lower())[-32:]
        else:
            raw = input.replace("-", "").lower()

        if len(raw) == 32:
            return f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}"

        raise ValueError(
            f"Could not extract a Notion page ID from: {input!r}. "
            "Please provide a valid Notion page URL or ID."
        )

    def _rich_text_to_str(self, rich_text: List[Dict[str, Any]]) -> str:
        parts = []
        # Notion splits a link in several runs when part of it is styled.
        for href, runs in groupby(rich_text, key=lambda part: part.get("href")):
            text = _plain_text(runs)
            if href and href.startswith("/"):  # a link to another page
                href = f"https://www.notion.so{href}"
            parts.append(_markdown_link(text, href) if href else text)
        return "".join(parts)

    def _table_to_markdown(self, block: Dict[str, Any]) -> str:
        rows = []
        for row in block.get("_children", []):
            cells = [self._rich_text_to_str(cell) for cell in row["table_row"]["cells"]]
            rows.append([cell.replace("|", "\\|").replace("\n", "<br>") for cell in cells])
        if not rows:
            return ""

        columns = len(rows[0])
        if not block["table"].get("has_column_header"):
            rows.insert(0, [""] * columns)  # a Markdown table can't do without a header
        rows.insert(1, ["---"] * columns)
        return "\n".join(f"| {' | '.join(row)} |" for row in rows)

    def _link_block_to_str(self, content: Dict[str, Any]) -> str:
        caption = content.get("caption", [])
        # The address of a file uploaded to Notion expires after an hour, so leave that out.
        url = content.get("url") or content.get("external", {}).get("url", "")
        if any(part.get("href") for part in caption):  # a link can't hold another one
            return f"{self._rich_text_to_str(caption)} {url}".rstrip()
        text = _plain_text(caption) or content.get("name", "")
        return _markdown_link(text, url) if url else text

    def _blocks_to_markdown(self, blocks: List[Dict[str, Any]], depth: int = 0) -> str:
        lines = []
        indent = "  " * depth

        for block in blocks:
            block_type = block.get("type", "")
            content = block.get(block_type, {})
            rich_text = content.get("rich_text", [])
            text = self._rich_text_to_str(rich_text)

            if block_type == "table":
                lines.append(self._table_to_markdown(block))
                continue  # its rows are its children

            if block_type == "heading_1":
                lines.append(f"# {text}")
            elif block_type == "heading_2":
                lines.append(f"## {text}")
            elif block_type == "heading_3":
                lines.append(f"### {text}")
            elif block_type == "heading_4":
                lines.append(f"#### {text}")
            elif block_type == "paragraph":
                lines.append(text)
            elif block_type == "bulleted_list_item":
                lines.append(f"{indent}- {text}")
            elif block_type == "numbered_list_item":
                lines.append(f"{indent}1. {text}")
            elif block_type == "to_do":
                mark = "x" if content.get("checked") else " "
                lines.append(f"{indent}- [{mark}] {text}")
            elif block_type == "quote":
                lines.append(f"> {text}")
            elif block_type == "code":
                language = content.get("language", "")
                lines.append(f"```{language}\n{_plain_text(rich_text)}\n```")
            elif block_type == "equation":
                lines.append(f"$$\n{content.get('expression', '')}\n$$")
            elif block_type in _LINK_BLOCKS:
                lines.append(self._link_block_to_str(content))
            elif block_type == "divider":
                lines.append("---")
            elif block_type in ("callout", "toggle"):
                lines.append(text)
            else:
                if text:
                    lines.append(text)

            children = block.get("_children", [])
            if children:
                # Only a list indents what is below it. Inside columns, that would make it code.
                below = depth + 1 if block_type in _LIST_ITEMS else depth
                lines.append(self._blocks_to_markdown(children, below))

        return "\n\n".join(line for line in lines if line)
