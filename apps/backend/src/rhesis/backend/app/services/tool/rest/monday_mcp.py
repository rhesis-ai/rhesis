"""monday.com for connections approved on monday.com's own page.

Such access only works on monday.com's MCP server. A pasted token runs the local server
in the SDK's ``monday.json.j2`` instead.
"""

import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlsplit

from markdownify import markdownify
from mcp.shared.exceptions import McpError

from rhesis.backend.app.services.tool.rest.mcp_base import McpServiceClient
from rhesis.backend.app.services.tool.rest.schemas import FetchedSource

logger = logging.getLogger(__name__)

#: More would take minutes and make a source nobody can work with.
MAX_BOARD_ITEMS = 500
#: monday.com refuses a query that could return too much, so 50 items of this size fail.
_ITEM_PAGE = 25
#: Updates, or paragraphs of a description, at once.
_PART_PAGE = 100

_LINK = re.compile(
    r"/(?:docs/(?P<doc>\d+)"
    r"|boards/(?P<board>\d+)(?:/views/(?P<view>\d+))?(?:/pulses/(?P<item>\d+)(?:/posts/\d+)?)?)/?$"
)
_WRONG_LINK = "Paste the link of a monday.com board, item or doc."
_REFUSED = "monday.com could not return this. Try again."
_NOTHING = "monday.com has nothing at this link, or you cannot open it."

_COLUMNS = (
    "column_values { text column { title } "
    "... on BoardRelationValue { display_value } ... on MirrorValue { display_value } }"
)
_UPDATES = "{ id body creator { name } replies { body creator { name } } }"
_DETAILS = (
    f"id name url {_COLUMNS} description {{ blocks(limit: {_PART_PAGE}) {{ content }} }} "
    f"updates(limit: {_PART_PAGE}) {_UPDATES}"
)
_ITEM = f"{_DETAILS} group {{ title }} subitems {{ {_DETAILS} }}"

_BOARD_QUERY = f"""query ($id: [ID!]) {{ boards(ids: $id) {{
  id name description url items_count
  items_page(limit: {_ITEM_PAGE}) {{ cursor items {{ {_ITEM} }} }}
}} }}"""
_NEXT_ITEMS_QUERY = f"""query ($cursor: String!) {{
  next_items_page(limit: {_ITEM_PAGE}, cursor: $cursor) {{ cursor items {{ {_ITEM} }} }}
}}"""
_ITEM_QUERY = f"query ($id: [ID!]) {{ items(ids: $id) {{ {_ITEM} }} }}"
_MORE_UPDATES_QUERY = f"""query ($id: [ID!], $page: Int!) {{
  items(ids: $id) {{ updates(limit: {_PART_PAGE}, page: $page) {_UPDATES} }}
}}"""
_MORE_BLOCKS_QUERY = f"""query ($id: [ID!], $page: Int!) {{
  items(ids: $id) {{ description {{ blocks(limit: {_PART_PAGE}, page: $page) {{ content }} }} }}
}}"""


def _updates(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    return item["updates"] or []


def _blocks(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    return (item.get("description") or {}).get("blocks") or []


class MondayMcpClient(McpServiceClient):
    """Reads boards, items and docs as the person who approved the connection."""

    name = "monday.com"

    async def _call(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            result = await self._client.call_tool(tool, arguments)
        except McpError as e:
            raise ValueError(f"monday.com refused the request. {e}") from e
        text = "".join(getattr(block, "text", "") for block in result.content)
        if result.isError:
            logger.warning("monday.com refused %s: %s", tool, text[:300])
            raise ValueError(_REFUSED)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # ``read_docs`` says in a sentence that nothing was found.
            logger.info("monday.com answered %s with text: %s", tool, text[:300])
            return {}

    async def _query(self, field: str, query: str, **variables: Any) -> Any:
        """Run a fixed query and return its *field*. The tool refuses to change data."""
        arguments = {"query": query, "variables": json.dumps(variables)}
        answer = (await self._call("all_api_read", arguments)).get(field)
        if answer is None:
            logger.warning("monday.com answered without %s", field)
            raise ValueError(_REFUSED)
        return answer

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Verify the connection by asking whose it is."""
        try:
            async with self._connected():
                me = await self._query("me", "query { me { account { name } } }")
        except ValueError as e:
            return {"is_authenticated": "No", "message": str(e)}
        return {"is_authenticated": "Yes", "message": f"Connected to {me['account']['name']}"}

    async def fetch_all(self, url: str, include_children: bool = False) -> List[FetchedSource]:
        """The board, item or doc at *url*. A board comes with all its items.

        Raises:
            ValueError: If the link is not one of those, or monday.com does not return it.
        """
        parts = urlsplit(url.strip())
        link = _LINK.fullmatch(parts.path)
        if not (parts.hostname or "").endswith(".monday.com") or not link:
            raise ValueError(_WRONG_LINK)
        board_id = self._scope.get("board_id")
        if board_id and link["board"] != board_id:
            raise ValueError(f"This connection only imports from board {board_id}.")
        async with self._connected():
            if link["doc"]:
                source = await self._doc({"type": "object_ids", "ids": [link["doc"]]})
            elif link["item"]:
                source = await self._item(link["item"])
            else:
                source = None
                if link["view"]:  # A doc can be a tab of a board.
                    source = await self._doc({"board_id": link["board"], "view_id": link["view"]})
                source = source or await self._board(link["board"])
        if not source:
            raise ValueError(_NOTHING)
        return [source]

    async def _doc(self, which: Dict[str, Any]) -> Optional[FetchedSource]:
        docs = (await self._call("read_docs", which)).get("data")
        if not docs:
            return None
        doc = docs[0]
        return FetchedSource(
            id=doc["object_id"],
            title=doc["name"],
            content=(doc.get("blocks_as_markdown") or "").strip(),
            url=doc["url"],
        )

    async def _item(self, item_id: str) -> Optional[FetchedSource]:
        items = await self._query("items", _ITEM_QUERY, id=[item_id])
        if not items:
            return None
        item = items[0]
        content = await self._describe(item, level=1)
        return FetchedSource(id=item["id"], title=item["name"], content=content, url=item["url"])

    async def _board(self, board_id: str) -> Optional[FetchedSource]:
        boards = await self._query("boards", _BOARD_QUERY, id=[board_id])
        if not boards:
            return None
        board = boards[0]
        if (board["items_count"] or 0) > MAX_BOARD_ITEMS:
            raise ValueError(
                f"This board has {board['items_count']} items. Rhesis imports boards of up to "
                f"{MAX_BOARD_ITEMS}. Paste the links of the items you need."
            )
        parts = [f"# {board['name']}", board.get("description") or ""]
        page = board["items_page"]
        while True:
            parts += [await self._describe(item, level=2) for item in page["items"]]
            if not page["cursor"]:
                break
            page = await self._query("next_items_page", _NEXT_ITEMS_QUERY, cursor=page["cursor"])
        return FetchedSource(
            id=board["id"], title=board["name"], content=_join(parts), url=board["url"]
        )

    async def _describe(self, item: Dict[str, Any], level: int) -> str:
        """An item as Markdown: its fields, description, updates and subitems."""
        fields = [("Group", item["group"]["title"])] if item.get("group") else []
        for value in item["column_values"]:
            text = value.get("text") or value.get("display_value")
            if text:
                fields.append((value["column"]["title"], text))
        parts = [
            f"{'#' * level} {item['name']}",
            "\n".join(f"- **{title}:** {text}" for title, text in fields),
            _plain(await self._all(item, _blocks, _MORE_BLOCKS_QUERY)),
        ]
        # monday.com gives the newest first.
        for update in reversed(await self._all(item, _updates, _MORE_UPDATES_QUERY)):
            parts += [_comment(update), *(_comment(reply) for reply in update["replies"] or [])]
        for subitem in item.get("subitems") or []:
            parts.append(await self._describe(subitem, level + 1))
        return _join(parts)

    async def _all(
        self,
        item: Dict[str, Any],
        read: Callable[[Dict[str, Any]], List[Dict[str, Any]]],
        query: str,
    ) -> List[Dict[str, Any]]:
        """What *read* finds in the item, with the pages that did not come with it."""
        found = page = read(item)
        number = 1
        while len(page) == _PART_PAGE:
            number += 1
            page = read((await self._query("items", query, id=[item["id"]], page=number))[0])
            found = found + page
        return found


def _join(parts: List[str]) -> str:
    return "\n\n".join(part.strip() for part in parts if part.strip())


def _comment(comment: Dict[str, Any]) -> str:
    author = (comment.get("creator") or {}).get("name") or "Unknown"
    # monday.com puts invisible marks around its text.
    return f"**{author}:** {markdownify(comment['body'].replace(chr(0xFEFF), '')).strip()}"


def _plain(blocks: List[Dict[str, Any]]) -> str:
    """The text of a description, which only comes in monday.com's own block format."""
    lines = []
    for block in blocks:
        content = block["content"]
        content = json.loads(content) if isinstance(content, str) else content or {}
        inserts = [part.get("insert") for part in content.get("deltaFormat") or []]
        lines.append("".join(text for text in inserts if isinstance(text, str)))
    return _join(lines)
