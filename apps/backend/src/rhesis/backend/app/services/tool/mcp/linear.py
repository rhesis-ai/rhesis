"""Read Linear items and create issues on Linear's MCP server, without a model.

One call returns the whole item in well under a second. A model in between has to
guess the shape of the request, retypes the text, and can leave parts out.
"""

import logging
import re
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import yaml
from mcp.shared.exceptions import McpError

from rhesis.backend.app.services.tool.rest.schemas import (
    TASK_LINK_TEXT,
    FetchedSource,
    IssueDestination,
)
from rhesis.sdk.agents.mcp import MCPClient

logger = logging.getLogger(__name__)

_ISSUE_KEY = re.compile(r"[A-Za-z][A-Za-z0-9]*-\d+")
_COMMENT = {"body": True, "author": True}
_COMMENTS = {**_COMMENT, "replies": {"select": _COMMENT}}

#: Per link type: Linear's name for it, and its title and text fields.
_KINDS: Dict[str, Tuple[str, str, Tuple[str, ...]]] = {
    "issue": ("Issue", "title", ("description",)),
    "project": ("Project", "name", ("description", "content")),
    "document": ("Document", "title", ("body",)),
}


def _parse(identifier: str) -> Tuple[str, str]:
    """The link type and the id to ask for, from a Linear link or an issue key."""
    identifier = identifier.strip()
    if _ISSUE_KEY.fullmatch(identifier):
        return "issue", identifier
    url = urlsplit(identifier)
    segments = url.path.strip("/").split("/")
    if url.hostname == "linear.app" and len(segments) >= 3 and segments[1] in _KINDS:
        return segments[1], f"https://linear.app{url.path}"
    raise ValueError("Paste the link of a Linear issue, project or document.")


async def _retrieve(client: MCPClient, kind: str, item_id: str, offset: int = 0) -> Dict[str, Any]:
    entity, title, texts = _KINDS[kind]
    comments: Dict[str, Any] = {"select": _COMMENTS}
    if offset:
        comments["offset"] = offset
    selection = {**dict.fromkeys((title, *texts, "url"), True), "comments": comments}
    result = await client.call_tool(
        "RetrieveEntities",
        {"entities": [{"type": entity, "id": item_id}], "selectByType": {entity: selection}},
    )
    answer = "\n".join(getattr(block, "text", "") for block in result.content)
    if result.isError:
        logger.error("Linear refused to return a %s: %s", kind, answer[:300])
        raise ValueError(f"Linear could not return this {kind}. Try again.")
    entities = (yaml.safe_load(answer) or {}).get("entities")
    if not entities:
        raise ValueError(f"Linear has no {kind} at this link, or your account cannot open it.")
    return entities[0]


def _items(listing: Any) -> List[Dict[str, Any]]:
    """A list field's items; a long list comes wrapped with its page."""
    return (listing.get("items") if isinstance(listing, dict) else listing) or []


def _comment(comment: Dict[str, Any]) -> str:
    author = (comment.get("author") or {}).get("name") or "Unknown"
    return f"**{author}:** {comment.get('body') or ''}"


def _to_markdown(title: str, texts: List[Optional[str]], comments: List[Dict[str, Any]]) -> str:
    parts = [f"# {title}", *(str(text).strip() for text in texts if text)]
    if comments:
        parts.append("## Comments")
    for comment in comments:
        parts.append(_comment(comment))
        parts.extend(_comment(reply) for reply in _items(comment.get("replies")))
    return "\n\n".join(parts)


async def extract_linear(client: MCPClient, identifier: str) -> List[FetchedSource]:
    """The issue, project or document at *identifier*, with its comments.

    Raises:
        ValueError: If the link is not one of those, or Linear does not return it.
    """
    kind, item_id = _parse(identifier)
    _, title_field, text_fields = _KINDS[kind]
    await client.connect()
    try:
        entity = await _retrieve(client, kind, item_id)
        listing = entity.get("comments")
        comments = _items(listing)
        while isinstance(listing, dict) and listing["page"]["hasMore"] and _items(listing):
            listing = (await _retrieve(client, kind, item_id, len(comments))).get("comments")
            comments = comments + _items(listing)
    finally:
        await client.disconnect()

    title = str(entity[title_field])
    return [
        FetchedSource(
            id=str(entity["id"]),
            title=title,
            content=_to_markdown(title, [entity.get(field) for field in text_fields], comments),
            url=entity.get("url"),
        )
    ]


class LinearIssues:
    """Creates Linear issues. *url* is the server that *token* is for."""

    destination_label = "Team"

    def __init__(self, token: str, url: str):
        headers = {"Authorization": f"Bearer {token}"}
        self._client = MCPClient("linear", "http", {"url": url, "headers": headers})

    def configured_destination(self, tool_metadata: Dict[str, Any]) -> Optional[IssueDestination]:
        return None

    @asynccontextmanager
    async def _connected(self) -> AsyncIterator[None]:
        try:
            await self._client.connect()
        except ConnectionError as e:
            logger.warning("Could not connect to Linear: %s", e)
            raise ValueError(
                "Linear no longer accepts this connection. Reconnect it on the Tools page."
                if str(e).startswith("401")
                else "Could not reach Linear. Try again."
            ) from e
        try:
            yield
        finally:
            await self._client.disconnect()

    async def _call(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            result = await self._client.call_tool(tool, arguments)
        except McpError as e:
            raise ValueError(f"Linear refused the request. {e}") from e
        answer = "\n".join(getattr(block, "text", "") for block in result.content)
        if result.isError:
            raise ValueError(f"Linear refused the request. {answer[:300]}")
        return yaml.safe_load(answer) or {}

    async def list_destinations(self) -> List[IssueDestination]:
        teams: List[Dict[str, Any]] = []
        async with self._connected():
            while True:
                answer = await self._call("ListTeams", {"limit": 50, "skip": len(teams)})
                found = answer["teams"] or []
                teams += found
                if not (answer["page"]["hasMore"] and found):
                    break
        return [IssueDestination(id=str(team["id"]), name=str(team["name"])) for team in teams]

    async def create_issue(
        self, team_id: str, title: str, description: str, link: str
    ) -> Dict[str, Any]:
        """Create an issue and return its ``issue_key`` and ``issue_url``."""
        arguments = {
            "team": {"id": team_id},
            "title": title,
            "description": f"{description}\n\n[{TASK_LINK_TEXT}]({link})".strip(),
        }
        async with self._connected():
            issue = (await self._call("CreateIssue", arguments))["issue"]
            key = str(issue["identifier"])
            return {"issue_key": key, "issue_url": await self._url(str(issue["id"]), key)}

    async def _url(self, issue_id: str, key: str) -> str:
        """The issue's address, which Linear leaves out when it creates one."""
        try:
            return str((await _retrieve(self._client, "issue", issue_id))["url"])
        except Exception as e:  # The issue exists by now, so the task must still get it.
            logger.warning("Linear did not return the address of %s: %s", key, type(e).__name__)
            return f"https://linear.app/issue/{key}"
