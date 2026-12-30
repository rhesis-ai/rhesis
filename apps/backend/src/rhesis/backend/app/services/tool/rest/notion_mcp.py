"""Read Notion pages for a connection approved on Notion's own page.

Such access only works on Notion's MCP server, while a pasted integration token only
works on its REST API. This client offers what ``NotionRestClient`` does, without a model.
"""

import json
import logging
import re
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Set

from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.services.tool.rest.notion import (
    DATABASE_LINK,
    NotionRestClient,
    _page_url,
    _skipped,
)
from rhesis.backend.app.services.tool.rest.notion_markdown import to_markdown
from rhesis.backend.app.services.tool.rest.schemas import FetchedSource
from rhesis.sdk.agents.mcp import MCPClient, MCPClientFactory

logger = logging.getLogger(__name__)

_CONTENT = re.compile(r"<content>\n(.*)\n</content>", re.S)
_CHILD = re.compile(
    r'<(?P<kind>page|database) url="(?P<url>[^"]+)"[^>]*?(?:/>|(?<!/)>(?P<title>.*?)</(?P=kind)>)',
    re.S,
)


class NotionMcpClient:
    """Fetches Notion pages as the person who approved the connection."""

    def __init__(self, access_token: str):
        self._credentials = {"NOTION_ACCESS_TOKEN": access_token}

    @asynccontextmanager
    async def _connected(self) -> AsyncIterator[MCPClient]:
        client = MCPClientFactory.from_provider("notion", self._credentials).create_client("notion")
        try:
            await client.connect()
            yield client
        finally:
            await client.disconnect()

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Verify the connection by asking whose it is."""
        try:
            async with self._connected() as client:
                user = (await self._call(client, "notion-get-self", {}))["user"]
        except (ConnectionError, ValueError, KeyError) as e:
            logger.warning("Notion connection check failed: %s", e)
            return {
                "is_authenticated": "No",
                "message": "Notion did not accept the connection. Reconnect it.",
            }
        return {"is_authenticated": "Yes", "message": f"Connected as {user['name']}"}

    async def fetch_all(
        self, page_id_or_url: str, include_children: bool = False
    ) -> List[FetchedSource]:
        """Fetch a Notion page, followed by its subpages if asked for."""
        page_id = NotionRestClient._extract_page_id(page_id_or_url)
        try:
            async with self._connected() as client:
                return await self._fetch_page(client, page_id, include_children, seen={page_id})
        except ConnectionError as e:
            raise UserFacingValueError(
                "Rhesis could not connect to Notion. Try again, or open the connection on the "
                "Tools page and reconnect it."
            ) from e

    async def _call(
        self, client: MCPClient, tool: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        result = await client.call_tool(tool, arguments)
        text = "".join(getattr(block, "text", "") for block in result.content)
        if not result.isError:
            return json.loads(text)
        logger.warning("Notion refused %s: %s", tool, text[:300])
        if "object_not_found" in text:
            raise UserFacingValueError(
                "Notion has no page at this link, or your account cannot open it."
            )
        raise UserFacingValueError("Notion could not return this page. Try again in a few minutes.")

    async def _fetch_page(
        self, client: MCPClient, page_id: str, include_children: bool, seen: Set[str]
    ) -> List[FetchedSource]:
        page = await self._call(client, "notion-fetch", {"id": page_id})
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
                    docs.extend(await self._fetch_page(client, child["id"], True, seen))
                except Exception as e:
                    logger.warning("Skipping subpage '%s' (%s): %s", child["title"], child["id"], e)
                    readable = isinstance(e, UserFacingValueError)
                    reason = e.message if readable else "Notion did not send it."
                    source.skipped.append(_skipped(child, reason))
        return docs
