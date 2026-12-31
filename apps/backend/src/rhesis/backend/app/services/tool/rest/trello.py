"""Trello REST API client. Reads boards and cards from their links."""

import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from rhesis.backend.app.services.tool.rest.mcp_base import comment_markdown
from rhesis.backend.app.services.tool.rest.schemas import FetchedSource

_API = "https://api.trello.com/1"
#: More would make a source nobody can work with.
MAX_BOARD_CARDS = 500

_LINK = re.compile(r"/(?P<kind>[bc])/(?P<id>\w+)(?:/.*)?")
_WRONG_LINK = "Paste the link of a Trello board or card."
_CARD_FIELDS = "name,desc,due,dueComplete,labels,shortUrl,idList,pos"


class TrelloRestClient:
    """Reads Trello as the person who approved the token."""

    def __init__(self, api_key: str, token: str):
        self._headers = {
            "Authorization": f'OAuth oauth_consumer_key="{api_key}", oauth_token="{token}"'
        }

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(headers=self._headers, timeout=30)

    async def _get(self, path: str, **params: str | int) -> Dict[str, Any]:
        async with self._http() as http:
            response = await http.get(_API + path, params=params)
        refused = response.status_code in (400, 401)
        # "invalid token", "invalid app token", "invalid key"
        if refused and re.match(r"invalid (app )?(token|key)", response.text):
            raise ValueError("Trello does not accept this token. Create a new one.")
        if refused or response.status_code in (403, 404):
            raise ValueError("Trello has nothing at this link, or you cannot open it.")
        if response.status_code == 429:
            raise ValueError("Trello is limiting requests. Try again in a minute.")
        response.raise_for_status()
        return response.json()

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        try:
            me = await self._get("/members/me", fields="fullName")
        except ValueError as e:
            return {"is_authenticated": "No", "message": str(e)}
        return {"is_authenticated": "Yes", "message": f"Connected as {me['fullName']}"}

    async def fetch_all(self, url: str, include_children: bool = False) -> List[FetchedSource]:
        """The board or card at *url*. A board comes with all its open cards.

        Raises:
            ValueError: If the link is not one of those, or Trello does not return it.
        """
        parts = urlsplit(url.strip())
        link = _LINK.fullmatch(parts.path)
        if parts.hostname not in ("trello.com", "www.trello.com") or not link:
            raise ValueError(_WRONG_LINK)
        return [await (self._board if link["kind"] == "b" else self._card)(link["id"])]

    async def _card(self, card_id: str) -> FetchedSource:
        card = await self._get(
            f"/cards/{card_id}",
            fields=_CARD_FIELDS,
            members="true",
            member_fields="fullName",
            list="true",
            board="true",
            board_fields="name",
            checklists="all",
            actions="commentCard",
            actions_limit=1000,
        )
        place = f"{card['board']['name']} / {card['list']['name']}"
        parts = [f"# {card['name']}", _card_text(card, card["members"], card["checklists"], place)]
        if comments := card["actions"]:
            parts.append("## Comments")
            for action in reversed(comments):  # Trello starts with the newest.
                author = {"name": (action.get("memberCreator") or {}).get("fullName")}
                parts.append(comment_markdown(author, action["data"]["text"]))
        return _source(card, card["shortUrl"], parts)

    async def _board(self, board_id: str) -> FetchedSource:
        board = await self._get(
            f"/boards/{board_id}",
            fields="name,desc,shortUrl",
            lists="open",
            list_fields="name",
            cards="visible",
            card_fields=f"{_CARD_FIELDS},idMembers",
            members="all",
            member_fields="fullName",
            checklists="all",
        )
        cards = board["cards"]
        if len(cards) > MAX_BOARD_CARDS:
            raise ValueError(
                f"This board has {len(cards)} cards. Rhesis imports boards of up to "
                f"{MAX_BOARD_CARDS}. Import its cards one by one."
            )
        parts = [f"# {board['name']}", board["desc"]]
        for column in board["lists"]:
            parts.append(f"## {column['name']}")
            for card in _in_order(cards):
                if card["idList"] != column["id"]:
                    continue
                members = [m for m in board["members"] if m["id"] in card["idMembers"]]
                checklists = [c for c in board["checklists"] if c["idCard"] == card["id"]]
                parts.append(f"### [{card['name']}]({card['shortUrl']})")
                parts.append(_card_text(card, members, checklists))
        return _source(board, board["shortUrl"], parts)


def _in_order(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """As they are arranged in Trello."""
    return sorted(items, key=lambda item: item["pos"])


def _source(item: Dict[str, Any], url: str, parts: List[str]) -> FetchedSource:
    content = "\n\n".join(part.strip() for part in parts if part.strip())
    return FetchedSource(id=item["id"], title=item["name"], content=content, url=url)


def _card_text(
    card: Dict[str, Any],
    members: List[Dict[str, Any]],
    checklists: List[Dict[str, Any]],
    place: Optional[str] = None,
) -> str:
    """A card's fields, description and checklists. Trello's texts are Markdown already."""
    due = card.get("due")
    fields = {
        "Status": "Complete" if card["dueComplete"] else None,
        "List": place,
        "Members": ", ".join(member["fullName"] for member in members),
        # With the time: the UTC day alone can be a day off for the reader.
        "Due": f"{due[:16].replace('T', ' ')} UTC" if due else None,
        # Many labels only have a color.
        "Labels": ", ".join(label["name"] or label["color"] or "" for label in card["labels"]),
    }
    parts = ["\n".join(f"- **{name}:** {value}" for name, value in fields.items() if value)]
    parts.append(card["desc"])
    for checklist in _in_order(checklists):
        lines = [
            f"- [{'x' if item['state'] == 'complete' else ' '}] {item['name']}"
            for item in _in_order(checklist["checkItems"])
        ]
        parts.append(f"**{checklist['name']}**\n\n" + "\n".join(lines))
    return "\n\n".join(part.strip() for part in parts if part.strip())
