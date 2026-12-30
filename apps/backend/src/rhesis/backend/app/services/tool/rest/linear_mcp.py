"""Read Linear items and create issues on Linear's MCP server, without a model.

One call returns the whole item in well under a second. A model in between has to
guess the shape of the request, retypes the text, and can leave parts out.
"""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import yaml

from rhesis.backend.app.services.tool.rest.mcp_base import McpServiceClient, comment_markdown
from rhesis.backend.app.services.tool.rest.schemas import (
    FetchedSource,
    IssueDestination,
    with_task_link,
)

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


def _parse_link(identifier: str) -> Tuple[str, str]:
    """The link type and the id to ask for, from a Linear link or an issue key."""
    identifier = identifier.strip()
    if _ISSUE_KEY.fullmatch(identifier):
        return "issue", identifier
    url = urlsplit(identifier)
    segments = url.path.strip("/").split("/")
    if url.hostname == "linear.app" and len(segments) >= 3 and segments[1] in _KINDS:
        return segments[1], f"https://linear.app{url.path}"
    raise ValueError("Paste the link of a Linear issue, project or document.")


def _items(listing: Any) -> List[Dict[str, Any]]:
    """A list field's items; a long list comes wrapped with its page."""
    return (listing.get("items") if isinstance(listing, dict) else listing) or []


def _to_markdown(title: str, texts: List[Optional[str]], comments: List[Dict[str, Any]]) -> str:
    parts = [f"# {title}", *(str(text).strip() for text in texts if text)]
    if comments:
        parts.append("## Comments")
    for comment in comments:
        parts.append(comment_markdown(comment.get("author"), comment.get("body")))
        parts.extend(
            comment_markdown(reply.get("author"), reply.get("body"))
            for reply in _items(comment.get("replies"))
        )
    return "\n\n".join(parts)


class LinearMcpClient(McpServiceClient):
    """Reads Linear items and creates issues, with an approved connection or an API key."""

    name = "Linear"
    destination_label = "Team"

    def _parse(self, text: str) -> Dict[str, Any]:
        return yaml.safe_load(text) or {}

    async def _check(self) -> str:
        user = (await self._call("GetCurrentUser", {"select": {"name": True}}))["user"]
        return f"Connected as {user['name']}"

    async def fetch_all(
        self, identifier: str, include_children: bool = False
    ) -> List[FetchedSource]:
        """The issue, project or document at *identifier*, with its comments.

        Raises:
            ValueError: If the link is not one of those, or Linear does not return it.
        """
        kind, item_id = _parse_link(identifier)
        _, title_field, text_fields = _KINDS[kind]
        async with self._connected():
            entity = await self._retrieve(kind, item_id)
            listing = entity.get("comments")
            comments = _items(listing)
            while isinstance(listing, dict) and listing["page"]["hasMore"] and _items(listing):
                listing = (await self._retrieve(kind, item_id, len(comments))).get("comments")
                comments = comments + _items(listing)

        title = str(entity[title_field])
        return [
            FetchedSource(
                id=str(entity["id"]),
                title=title,
                content=_to_markdown(title, [entity.get(field) for field in text_fields], comments),
                url=entity.get("url"),
            )
        ]

    async def _retrieve(self, kind: str, item_id: str, offset: int = 0) -> Dict[str, Any]:
        entity, title, texts = _KINDS[kind]
        comments: Dict[str, Any] = {"select": _COMMENTS}
        if offset:
            comments["offset"] = offset
        selection = {**dict.fromkeys((title, *texts, "url"), True), "comments": comments}
        request = {
            "entities": [{"type": entity, "id": item_id}],
            "selectByType": {entity: selection},
        }
        try:
            entities = (await self._call("RetrieveEntities", request)).get("entities")
        except ValueError as e:
            raise ValueError(f"Linear could not return this {kind}. Try again.") from e
        if not entities:
            raise ValueError(f"Linear has no {kind} at this link, or your account cannot open it.")
        return entities[0]

    def configured_destination(self, tool_metadata: Dict[str, Any]) -> Optional[IssueDestination]:
        return None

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
            "description": with_task_link(description, link),
        }
        async with self._connected():
            issue = (await self._create("CreateIssue", arguments))["issue"]
            key = str(issue["identifier"])
            return {"issue_key": key, "issue_url": await self._url(str(issue["id"]), key)}

    async def _url(self, issue_id: str, key: str) -> str:
        """The issue's address, which Linear leaves out when it creates one."""
        try:
            return str((await self._retrieve("issue", issue_id))["url"])
        except Exception as e:  # The issue exists by now, so the task must still get it.
            logger.warning("Linear did not return the address of %s: %s", key, type(e).__name__)
            return f"https://linear.app/issue/{key}"
