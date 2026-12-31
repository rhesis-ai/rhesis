"""Importing from Trello. The answers are shaped like its API's."""

import json

import httpx
import pytest

from rhesis.backend.app.services.tool.providers import get_manifest
from rhesis.backend.app.services.tool.providers.spec import FieldStore, ProviderFieldError
from rhesis.backend.app.services.tool.providers.validation import (
    prepare_credentials,
    validate_store,
)
from rhesis.backend.app.services.tool.rest import trello
from rhesis.backend.app.services.tool.rest.config import build_client
from rhesis.backend.app.services.tool.rest.trello import TrelloRestClient
from rhesis.sdk.agents.mcp.client import MCPClientFactory

BASE = "https://trello.com"


class FakeTrello:
    """Gives every request the same answer. Text comes with the status to refuse with."""

    def __init__(self):
        self.answer: dict | tuple[int, str] = {}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.answer, tuple):
            status, text = self.answer
            return httpx.Response(status, text=text)
        return httpx.Response(200, json=self.answer)


@pytest.fixture
def server(monkeypatch):
    fake = FakeTrello()
    monkeypatch.setattr(
        TrelloRestClient,
        "_http",
        lambda self: httpx.AsyncClient(headers=self._headers, transport=httpx.MockTransport(fake)),
    )
    return fake


@pytest.fixture
def client():
    return build_client("trello", {"TRELLO_TOKEN": "t"})


def _card(name: str = "Refunds", **extra) -> dict:
    return {
        "id": name,
        "name": name,
        "desc": "",
        "due": None,
        "dueComplete": False,
        "labels": [],
        "shortUrl": f"{BASE}/c/{name}",
        "idList": "todo",
        "idMembers": [],
        "pos": 1,
        **extra,
    }


def _checklist(name: str, card: str, pos: int = 1) -> dict:
    items = [
        {"name": "Second", "state": "incomplete", "pos": 2},
        {"name": "First", "state": "complete", "pos": 1},
    ]
    return {"name": name, "idCard": card, "pos": pos, "checkItems": items}


def _comment(text: str, author: str | None) -> dict:
    return {"data": {"text": text}, "memberCreator": author and {"fullName": author}}


@pytest.mark.asyncio
class TestCards:
    async def test_everything_in_a_card(self, server, client):
        server.answer = _card(
            desc="Within **30 days**.\n",
            due="2027-01-15T11:00:00.000Z",
            dueComplete=True,
            labels=[{"name": "money", "color": "red"}, {"name": "", "color": "blue"}],
            members=[{"fullName": "Ada"}, {"fullName": "Bo"}],
            board={"name": "Bot"},
            list={"name": "Doing"},
            checklists=[_checklist("Later", "Refunds", 2), _checklist("Steps", "Refunds")],
            actions=[_comment("Newer", None), _comment("Older", "Ada")],
        )
        (source,) = await client.fetch_all(f" {BASE}/c/AbC123/7-refunds?filter=x ")
        items = "- [x] First\n- [ ] Second"
        assert source.content == (
            "# Refunds\n\n"
            "- **Status:** Complete\n- **List:** Bot / Doing\n- **Members:** Ada, Bo\n"
            "- **Due:** 2027-01-15 11:00 UTC\n- **Labels:** money, blue\n\n"
            "Within **30 days**.\n\n"
            f"**Steps**\n\n{items}\n\n**Later**\n\n{items}\n\n"
            "## Comments\n\n**Ada:** Older\n\n**Unknown:** Newer"
        )
        assert (source.id, source.title, source.url) == ("Refunds", "Refunds", f"{BASE}/c/Refunds")
        (request,) = server.requests
        assert request.url.path == "/1/cards/AbC123"
        assert request.url.params["actions"] == "commentCard"


@pytest.mark.asyncio
class TestBoards:
    async def test_cards_under_their_lists(self, server, client):
        server.answer = {
            "id": "b1",
            "name": "Bot",
            "desc": "All of it.",
            "shortUrl": f"{BASE}/b/b1",
            "lists": [{"id": "todo", "name": "To do"}, {"id": "done", "name": "Done"}],
            "members": [{"id": "m1", "fullName": "Ada"}, {"id": "m2", "fullName": "Bo"}],
            "cards": [
                _card("Two", pos=2, idMembers=["m2"]),
                _card("One", pos=1, desc="Text"),
                _card("Old", idList="done", dueComplete=True),
            ],
            "checklists": [_checklist("Steps", "Two")],
        }
        (source,) = await client.fetch_all(f"{BASE}/b/b1/bot")
        assert source.content == (
            "# Bot\n\nAll of it.\n\n## To do\n\n"
            f"### [One]({BASE}/c/One)\n\nText\n\n"
            f"### [Two]({BASE}/c/Two)\n\n- **Members:** Bo\n\n"
            "**Steps**\n\n- [x] First\n- [ ] Second\n\n"
            f"## Done\n\n### [Old]({BASE}/c/Old)\n\n- **Status:** Complete"
        )
        assert (source.id, source.title, source.url) == ("b1", "Bot", f"{BASE}/b/b1")

    async def test_a_very_large_board(self, server, client, monkeypatch):
        monkeypatch.setattr(trello, "MAX_BOARD_CARDS", 1)
        server.answer = {"cards": [_card(), _card()]}
        with pytest.raises(ValueError, match="This board has 2 cards"):
            await client.fetch_all(f"{BASE}/b/b1")


@pytest.mark.asyncio
class TestRefusals:
    @pytest.mark.parametrize(
        "status, text, message",
        [
            (400, "invalid token", "does not accept this token"),
            (401, "invalid app token", "does not accept this token"),
            (401, "invalid key", "does not accept this token"),
            (400, "invalid id", "nothing at this link"),
            (401, "unauthorized permission requested", "nothing at this link"),
            (404, "Board not found", "nothing at this link"),
            (429, "Rate limit exceeded", "limiting requests"),
        ],
    )
    async def test_messages(self, server, client, status, text, message):
        server.answer = (status, text)
        with pytest.raises(ValueError, match=message):
            await client.fetch_all(f"{BASE}/b/b1")

    @pytest.mark.parametrize(
        "url", [f"{BASE}/u/ada/boards", f"{BASE}/w/team", "https://trello.example.com/b/b1", "b1"]
    )
    async def test_other_links(self, server, client, url):
        with pytest.raises(ValueError, match="Paste the link of a Trello board or card"):
            await client.fetch_all(url)
        assert server.requests == []


@pytest.mark.asyncio
class TestConnection:
    @pytest.mark.parametrize(
        "own_key, sent",
        [({}, "79f7dd57f9ef86402e26bf96e1efd184"), ({"TRELLO_API_KEY": "own"}, "own")],
    )
    async def test_a_token_is_sent_with_the_key_it_was_made_for(self, server, own_key, sent):
        server.answer = {"fullName": "Ada"}
        answer = await build_client("trello", {"TRELLO_TOKEN": "t", **own_key}).health_check()
        assert answer == {"is_authenticated": "Yes", "message": "Connected as Ada"}
        header = server.requests[0].headers["Authorization"]
        assert header == f'OAuth oauth_consumer_key="{sent}", oauth_token="t"'

    async def test_a_token_that_no_longer_works(self, server, client):
        server.answer = (401, "invalid token")
        answer = await client.health_check()
        assert answer["is_authenticated"] == "No"
        assert "does not accept this token" in answer["message"]

    @pytest.mark.parametrize(
        "own_key, sent",
        [({}, "79f7dd57f9ef86402e26bf96e1efd184"), ({"TRELLO_API_KEY": "own"}, "own")],
    )
    async def test_queries_use_the_same_key(self, own_key, sent):
        factory = MCPClientFactory.from_provider("trello", {"TRELLO_TOKEN": "t", **own_key})
        env = factory.config_dict["mcpServers"]["trello"]["env"]
        assert env == {"TRELLO_API_KEY": sent, "TRELLO_TOKEN": "t"}


class TestReplacingTheToken:
    """On a connection that has its own key."""

    STORED = json.dumps({"TRELLO_API_KEY": "own", "TRELLO_TOKEN": "old"})

    def _update(self, sent: dict) -> dict:
        manifest = get_manifest("trello")
        merged = prepare_credentials(manifest, sent, existing_credentials_json=self.STORED)
        validate_store(manifest, FieldStore.CREDENTIALS, merged)
        return merged

    def test_a_token_from_the_form_is_not_mixed_with_the_old_key(self):
        assert self._update({"TRELLO_TOKEN": "new"}) == {"TRELLO_TOKEN": "new"}

    def test_a_key_sent_with_its_token_is_kept(self):
        both = {"TRELLO_API_KEY": "own", "TRELLO_TOKEN": "new"}
        assert self._update(both) == both

    @pytest.mark.parametrize("sent", [{}, {"TRELLO_TOKEN": ""}])
    def test_an_update_without_a_token_is_refused(self, sent):
        with pytest.raises(ProviderFieldError):
            self._update(sent)
