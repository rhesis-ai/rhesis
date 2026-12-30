"""monday.com connections approved on its page. The answers are shaped like its server's."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from rhesis.backend.app.services.tool.mcp.operations import _approved_client
from rhesis.backend.app.services.tool.rest import monday_mcp
from rhesis.backend.app.services.tool.rest.monday_mcp import MAX_BOARD_ITEMS, MondayMcpClient
from rhesis.sdk.agents.mcp import MCPClientFactory

BASE = "https://acme.monday.com"


class FakeMonday:
    """monday.com's server: gives its answers in order and keeps what it was asked."""

    def __init__(self):
        self.answers: list = []
        self.calls: list[tuple[str, dict]] = []
        self.client = MagicMock(
            connect=AsyncMock(),
            disconnect=AsyncMock(),
            call_tool=self.call_tool,
            transport_type="http",
        )

    async def call_tool(self, tool, arguments):
        self.calls.append((tool, arguments))
        answer = self.answers.pop(0)
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return SimpleNamespace(
            isError=text.startswith("Error:"), content=[SimpleNamespace(text=text)]
        )

    def variables(self, call: int) -> dict:
        return json.loads(self.calls[call][1]["variables"])


@pytest.fixture
def server():
    return FakeMonday()


@pytest.fixture
def monday(server):
    return MondayMcpClient(server.client)


def _update(body: str, *replies: str, author: str | None = "Ada") -> dict:
    creator = {"name": author} if author else None
    return {
        "body": f"<p>\ufeff{body}</p>",
        "creator": creator,
        "replies": [{"body": reply, "creator": {"name": "Bo"}} for reply in replies],
    }


def _item(name: str, **extra) -> dict:
    return {
        "id": "7",
        "name": name,
        "url": f"{BASE}/boards/1/pulses/7",
        "group": {"title": "To do"},
        "column_values": [],
        "description": None,
        "updates": [],
        "subitems": [],
        **extra,
    }


def _board(*items: dict, cursor: str | None = None, count: int = 1) -> dict:
    board = {
        "id": "1",
        "name": "Support",
        "description": None,
        "url": f"{BASE}/boards/1",
        "items_count": count,
        "items_page": {"cursor": cursor, "items": list(items)},
    }
    return {"boards": [board]}


DOC = {
    "data": [
        {
            "object_id": "5",
            "name": "Policy",
            "url": f"{BASE}/docs/5",
            "blocks_as_markdown": "## Refunds\n\n ",
        }
    ]
}


def test_an_approved_connection_skips_the_model():
    approved = MCPClientFactory.from_provider("monday", {"MONDAY_ACCESS_TOKEN": "t"})
    client = approved.create_client("monday")
    assert client.transport_params["headers"]["Authorization"] == "Bearer t"
    assert isinstance(_approved_client("monday", client), MondayMcpClient)
    pasted = MCPClientFactory.from_provider("monday", {"MONDAY_TOKEN": "t"})
    assert _approved_client("monday", pasted.create_client("monday")) is None


@pytest.mark.asyncio
class TestImport:
    async def test_an_item(self, server, monday):
        subitem = _item("Ask legal", group=None, updates=[_update("Asked")])
        text = [{"insert": "Within "}, {"insert": "30 days"}, {"insert": {"mention": 1}}]
        item = _item(
            "Refunds",
            column_values=[
                {"text": "Done", "column": {"title": "Status"}},
                {"text": "", "column": {"title": "Owner"}},
                {"text": None, "display_value": "Policy", "column": {"title": "Linked"}},
            ],
            description={"blocks": [{"content": json.dumps({"deltaFormat": text})}]},
            updates=[
                _update("Newer", author=None),
                _update('<strong>Older</strong>, see <a href="https://a.b">this</a>', "Thanks"),
            ],
            subitems=[subitem],
        )
        server.answers = [{"items": [item]}]
        (source,) = await monday.fetch_all(f" {BASE}/boards/1/views/2/pulses/7?a=b ")
        assert source.content == (
            "# Refunds\n\n"
            "- **Group:** To do\n- **Status:** Done\n- **Linked:** Policy\n\n"
            "Within 30 days\n\n"
            "**Ada:** **Older**, see [this](https://a.b)\n\n**Bo:** Thanks\n\n"
            "**Unknown:** Newer\n\n"
            "## Ask legal\n\n**Ada:** Asked"
        )
        assert (source.id, source.title) == ("7", "Refunds")
        assert server.calls[0][0] == "all_api_read"
        assert server.variables(0) == {"id": ["7"]}
        server.client.disconnect.assert_awaited_once()

    async def test_what_did_not_come_with_the_item(self, server, monday, monkeypatch):
        monkeypatch.setattr(monday_mcp, "_PART_PAGE", 1)
        block = {"content": {"deltaFormat": [{"insert": "one"}]}}
        item = _item("Long", description={"blocks": [block]}, updates=[_update("second")])
        server.answers = [
            {"items": [item]},
            {"items": [{"description": {"blocks": []}}]},
            {"items": [{"updates": [_update("first")]}]},
            {"items": [{"updates": []}]},
        ]
        (source,) = await monday.fetch_all(f"{BASE}/boards/1/pulses/7/posts/3")
        assert source.content.endswith("one\n\n**Ada:** first\n\n**Ada:** second")
        assert [server.variables(n)["page"] for n in (1, 2, 3)] == [2, 2, 3]

    async def test_a_board_with_all_its_items(self, server, monday):
        server.answers = [
            _board(_item("One"), cursor="c"),
            {"next_items_page": {"cursor": None, "items": [_item("Two")]}},
        ]
        (source,) = await monday.fetch_all(f"{BASE}/boards/1")
        assert source.content == (
            "# Support\n\n## One\n\n- **Group:** To do\n\n## Two\n\n- **Group:** To do"
        )
        assert server.variables(1) == {"cursor": "c"}

    async def test_a_board_that_is_too_large(self, server, monday):
        server.answers = [_board(count=MAX_BOARD_ITEMS + 1)]
        with pytest.raises(ValueError, match="This board has 501 items"):
            await monday.fetch_all(f"{BASE}/boards/1")

    @pytest.mark.parametrize(
        "path, asked",
        [
            ("docs/5", {"type": "object_ids", "ids": ["5"]}),
            ("boards/1/views/2", {"board_id": "1", "view_id": "2"}),
        ],
    )
    async def test_a_doc(self, server, monday, path, asked):
        server.answers = [DOC]
        (source,) = await monday.fetch_all(f"{BASE}/{path}")
        assert (source.title, source.content) == ("Policy", "## Refunds")
        assert server.calls == [("read_docs", asked)]

    async def test_a_tab_that_is_not_a_doc(self, server, monday):
        server.answers = ["No doc found for view 2 on board 1.", _board()]
        (source,) = await monday.fetch_all(f"{BASE}/boards/1/views/2")
        assert source.title == "Support"

    @pytest.mark.parametrize(
        "path, answer",
        [
            ("boards/9", {"boards": []}),
            ("boards/1/pulses/9", {"items": []}),
            ("docs/9", "No documents found matching the specified criteria."),
        ],
    )
    async def test_something_that_is_not_there(self, server, monday, path, answer):
        server.answers = [answer]
        with pytest.raises(ValueError, match="nothing at this link, or you cannot open it"):
            await monday.fetch_all(f"{BASE}/{path}")

    @pytest.mark.parametrize(
        "url",
        [
            f"{BASE}/workspaces/1",
            f"{BASE}/boards/1/other",
            "https://monday.com/boards/1",
            "https://acme.monday.com.example.com/boards/1",
            "not a link",
        ],
    )
    async def test_other_links(self, server, monday, url):
        with pytest.raises(ValueError, match="Paste the link of a monday.com board"):
            await monday.fetch_all(url)
        assert server.calls == []

    async def test_a_connection_limited_to_one_board(self, server):
        limited = _approved_client("monday", server.client, {"board_id": "1"})
        server.answers = [_board()]
        (source,) = await limited.fetch_all(f"{BASE}/boards/1")
        assert source.title == "Support"
        for path in ("boards/2", "boards/2/pulses/7", "docs/5"):
            with pytest.raises(ValueError, match="only imports from board 1"):
                await limited.fetch_all(f"{BASE}/{path}")
        assert len(server.calls) == 1

    @pytest.mark.parametrize(
        "answer",
        ["Error: Max allowed complexity per request exceeded", "Something else", {"errors": []}],
    )
    async def test_an_answer_without_the_board(self, server, monday, answer):
        server.answers = [answer]
        with pytest.raises(ValueError, match="could not return this"):
            await monday.fetch_all(f"{BASE}/boards/1")


@pytest.mark.asyncio
class TestConnection:
    async def test_works(self, server, monday):
        server.answers = [{"me": {"account": {"name": "Acme"}}}]
        answer = await monday.health_check(tool_metadata=None)
        assert answer == {"is_authenticated": "Yes", "message": "Connected to Acme"}

    async def test_an_answer_without_an_account(self, server, monday):
        server.answers = [{"errors": []}]
        answer = await monday.health_check()
        assert answer["is_authenticated"] == "No"
        assert "could not return this" in answer["message"]

    async def test_fails(self, server, monday):
        server.client.connect.side_effect = ConnectionError("401 Unauthorized")
        answer = await monday.health_check()
        assert answer["is_authenticated"] == "No"
        assert "Reconnect it" in answer["message"]
