"""Read Notion pages for a connection approved on Notion's own page.

Such access only works on Notion's MCP server, while a pasted integration token only
works on its REST API. This client offers what ``NotionRestClient`` does, without a model.
"""

import logging
import re
from typing import List, Set

from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.services.tool.rest.mcp_base import McpServiceClient
from rhesis.backend.app.services.tool.rest.notion import (
    DATABASE_LINK,
    NotionRestClient,
    _page_url,
    _skipped,
)
from rhesis.backend.app.services.tool.rest.notion_markdown import to_markdown
from rhesis.backend.app.services.tool.rest.schemas import FetchedSource

logger = logging.getLogger(__name__)

NOTION_MCP_URL = "https://mcp.notion.com/mcp"

_CONTENT = re.compile(r"<content>\n(.*)\n</content>", re.S)
_CHILD = re.compile(
    r'<(?P<kind>page|database) url="(?P<url>[^"]+)"[^>]*?(?:/>|(?<!/)>(?P<title>.*?)</(?P=kind)>)',
    re.S,
)


class NotionMcpClient(McpServiceClient):
    """Fetches Notion pages as the person who approved the connection."""

    name = "Notion"
    url = NOTION_MCP_URL

    def _refusal(self, text: str) -> ValueError:
        if "object_not_found" in text:
            return UserFacingValueError(
                "Notion has no page at this link, or your account cannot open it."
            )
        return UserFacingValueError(
            "Notion could not return this page. Try again in a few minutes."
        )

    async def _check(self) -> str:
        """Ask whose connection it is."""
        user = (await self._call("notion-get-self", {})).get("user")
        if not user:
            raise ValueError("Notion did not accept the connection. Reconnect it.")
        return f"Connected as {user['name']}"

    async def fetch_all(
        self, page_id_or_url: str, include_children: bool = False
    ) -> List[FetchedSource]:
        """Fetch a Notion page, followed by its subpages if asked for."""
        page_id = NotionRestClient._extract_page_id(page_id_or_url)
        async with self._connected():
            return await self._fetch_page(page_id, include_children, seen={page_id})

    async def _fetch_page(
        self, page_id: str, include_children: bool, seen: Set[str]
    ) -> List[FetchedSource]:
        page = await self._call("notion-fetch", {"id": page_id})
        metadata = page.get("metadata") or {}
        if metadata.get("type") != "page":
            raise UserFacingValueError(DATABASE_LINK)
        if page.get("truncated") or metadata.get("truncated"):
            raise UserFacingValueError(
                f"The page '{page['title']}' is too long: Notion left out a part of it. "
                "Split it into smaller pages, or connect Notion with an integration token."
            )

        found = _CONTENT.search(page["text"])  # an empty page has none
        content = found[1] if found else ""
        source = FetchedSource(
            id=page_id,
            title=page["title"] or "Untitled",
            content=to_markdown(content),
            url=_page_url(page_id),
        )
        docs = [source]
        for match in _CHILD.finditer(content):
            child = {
                "id": NotionRestClient._extract_page_id(match["url"]),
                "title": to_markdown(match["title"] or "") or "Untitled",
            }
            # A synced block can show a subpage again, even inside that subpage.
            if child["id"] in seen:
                continue
            seen.add(child["id"])
            if match["kind"] == "database":
                source.skipped.append(_skipped(child, "Databases are not imported."))
            elif include_children:
                try:
                    docs.extend(await self._fetch_page(child["id"], True, seen))
                except Exception as e:
                    logger.warning("Skipping subpage '%s' (%s): %s", child["title"], child["id"], e)
                    readable = isinstance(e, UserFacingValueError)
                    reason = e.message if readable else "Notion did not send it."
                    source.skipped.append(_skipped(child, reason))
        return docs
