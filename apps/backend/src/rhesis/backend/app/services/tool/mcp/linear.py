"""Read a Linear item straight from Linear's MCP server, without a model.

One call returns the whole item in well under a second. A model in between has to
guess the shape of the request, retypes the text, and can leave parts out.
"""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import yaml

from rhesis.backend.app.services.tool.rest.schemas import FetchedSource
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
