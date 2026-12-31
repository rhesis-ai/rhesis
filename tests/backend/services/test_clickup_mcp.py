"""ClickUp connections approved on its page. The answers are shaped like its server's."""

import json

import pytest

from rhesis.backend.app.services.tool.mcp.operations import _direct_client
from rhesis.backend.app.services.tool.rest import clickup_mcp
from rhesis.backend.app.services.tool.rest.clickup_mcp import ClickUpMcpClient
from rhesis.sdk.agents.mcp import MCPClientFactory
from tests.backend.services._mcp import mcp_answer, mcp_client

BASE = "https://app.clickup.com"


class FakeClickUp:
    """ClickUp's server: answers each tool from its list, in order. Text is a refusal."""

    def __init__(self):
        self.answers: dict[str, list] = {"clickup_get_task_comments": [{"comments": []}]}
        self.calls: list[tuple[str, dict]] = []
        self.client = mcp_client(self.call_tool)

    async def call_tool(self, tool, arguments):
        self.calls.append((tool, arguments))
        answer = self.answers[tool].pop(0)
        refused = isinstance(answer, str)
        return mcp_answer(json.dumps({"error": answer} if refused else answer), refused)


@pytest.fixture
def server():
    return FakeClickUp()


@pytest.fixture
def clickup(server):
    return ClickUpMcpClient(server.client)


def _task(**extra) -> dict:
    return {"id": "a1", "name": "Refunds", "url": f"{BASE}/t/a1", "status": "to-do", **extra}


def _comment(text: str, **extra) -> dict:
    return {
        "id": text,
        "date": f"date of {text}",
        "comment_text": f"{text}\n",
        "user": {"username": "Ada"},
        "reply_count": 0,
        **extra,
    }


def test_an_approved_connection_only_reads():
    approved = MCPClientFactory.from_provider("clickup", {"CLICKUP_ACCESS_TOKEN": "t"})
    client = approved.create_client("clickup")
    assert client.transport_params["headers"]["Authorization"] == "Bearer t"
    assert isinstance(_direct_client("clickup", client), ClickUpMcpClient)
    # ClickUp itself lets a read-only connection change tasks.
    assert client.included_tools
    assert all(
        "_get_" in t or "_list_" in t or "_filter_" in t or "_search" in t
        for t in client.included_tools
    )

    credentials = {"CLICKUP_API_KEY": "t", "CLICKUP_TEAM_ID": "1"}
    pasted = MCPClientFactory.from_provider("clickup", credentials)
    assert _direct_client("clickup", pasted.create_client("clickup")) is None


@pytest.mark.asyncio
class TestTasks:
    async def test_everything_in_a_task(self, server, clickup):
        server.answers["clickup_get_task"] = [
            _task(
                markdown_description="Within **30 days**.",
                priority={"priority": "high"},
                assignees=[{"username": "Ada"}, {"username": "Bo"}],
                tags=[{"name": "money"}],
                custom_fields=[
                    {"name": "Team", "value": {"id": "1", "name": "Support"}},
                    {"name": "Areas", "value": [{"id": "1", "label": "EU"}, {"label": "US"}]},
                    {"name": "Score", "value": 0},
                ],
                checklists=[
                    {
                        "name": "Steps",
                        "items": [{"name": "Ask", "resolved": True}, {"name": "Tell"}],
                    }
                ],
                subtasks=[{"name": "Legal", "url": f"{BASE}/t/b2", "status": "done"}],
            )
        ]
        server.answers["clickup_get_task_comments"] = [
            {"comments": [_comment("Newer", user=None), _comment("Older", reply_count=2)]}
        ]
        server.answers["clickup_get_threaded_comments"] = [
            {"comments": [_comment("Second"), _comment("First")]}
        ]
        (source,) = await clickup.fetch_all(f" {BASE}/t/a1?comment=1 ")
        assert source.content == (
            "# Refunds\n\n"
            "- **Status:** to-do\n- **Priority:** high\n- **Assignees:** Ada, Bo\n"
            "- **Tags:** money\n- **Team:** Support\n- **Areas:** EU, US\n- **Score:** 0\n\n"
            "Within **30 days**.\n\n"
            "## Steps\n\n- [x] Ask\n- [ ] Tell\n\n"
            f"## Subtasks\n\n- [Legal]({BASE}/t/b2) (done)\n\n"
            "## Comments\n\n**Ada:** Older\n\n**Ada:** First\n\n**Ada:** Second\n\n"
            "**Unknown:** Newer"
        )
        assert (source.id, source.title, source.url) == ("a1", "Refunds", f"{BASE}/t/a1")

    async def test_a_bare_task_takes_two_calls(self, server, clickup):
        server.answers["clickup_get_task"] = [_task()]
        (source,) = await clickup.fetch_all(f"{BASE}/t/a1")
        assert source.content == "# Refunds\n\n- **Status:** to-do"
        assert len(server.calls) == 2

    @pytest.mark.parametrize(
        "path, asked",
        [
            ("t/a1", {"task_id": "a1"}),
            ("t/9/DEV-12", {"task_id": "DEV-12", "workspace_id": "9"}),
            ("9/t/a1/", {"task_id": "a1", "workspace_id": "9"}),
        ],
    )
    async def test_every_kind_of_link(self, server, clickup, path, asked):
        server.answers["clickup_get_task"] = [_task()]
        await clickup.fetch_all(f"{BASE}/{path}")
        sent = dict(server.calls[0][1])
        sent.pop("include")
        assert sent == asked

    async def test_comments_are_read_to_the_end(self, server, clickup, monkeypatch):
        monkeypatch.setattr(clickup_mcp, "_COMMENT_PAGE", 1)
        server.answers["clickup_get_task"] = [_task()]
        server.answers["clickup_get_task_comments"] = [
            {"comments": [_comment("Newer")]},
            {"comments": [_comment("Older")]},
            {"comments": []},
        ]
        (source,) = await clickup.fetch_all(f"{BASE}/t/a1")
        assert source.content.endswith("**Ada:** Older\n\n**Ada:** Newer")
        following = server.calls[2][1]
        assert (following["start"], following["start_id"]) == ("date of Newer", "Newer")


@pytest.mark.asyncio
class TestDocs:
    async def test_all_pages_in_reading_order(self, server, clickup):
        listing = [{"id": "p1", "pages": [{"id": "p2"}]}, {"id": "p3"}]
        server.answers["clickup_list_document_pages"] = [{"pages": listing}]
        server.answers["clickup_get_document_pages"] = [
            {
                "pages": [
                    {"id": "p3", "name": "", "content": ""},
                    {"id": "p1", "name": "Refunds", "content": "Within 30 days.\n"},
                    {"id": "p2", "name": "Exceptions", "content": "One year."},
                ]
            }
        ]
        (source,) = await clickup.fetch_all(f"{BASE}/9/v/dc/d-1/p2")
        assert source.content == (
            "# Refunds\n\nWithin 30 days.\n\n# Exceptions\n\nOne year.\n\n# Untitled"
        )
        assert (source.title, source.url) == ("Refunds", f"{BASE}/9/docs/d-1")
        assert server.calls[1][1]["page_ids"] == ["p1", "p2", "p3"]

    async def test_a_page_that_does_not_come_back(self, server, clickup):
        server.answers["clickup_list_document_pages"] = [{"pages": [{"id": "p1"}]}]
        server.answers["clickup_get_document_pages"] = [{"pages": []}]
        with pytest.raises(ValueError, match="left out 1 pages"):
            await clickup.fetch_all(f"{BASE}/9/docs/d-1")

    async def test_an_empty_doc(self, server, clickup):
        server.answers["clickup_list_document_pages"] = [{"pages": []}]
        with pytest.raises(ValueError, match="has no pages"):
            await clickup.fetch_all(f"{BASE}/9/docs/d-1")


@pytest.mark.asyncio
class TestRefusals:
    @pytest.mark.parametrize(
        "answer, message",
        [
            ("Task not found, or you don't have access to it.", "nothing at this link"),
            ("Failed to list document pages: Access denied", "nothing at this link"),
            ("RATE_LIMIT_EXCEEDED", "used all the calls"),
            ("busy", "ClickUp refused the request"),
        ],
    )
    async def test_messages(self, server, clickup, answer, message):
        server.answers["clickup_get_task"] = [answer]
        with pytest.raises(ValueError, match=message):
            await clickup.fetch_all(f"{BASE}/t/a1")

    @pytest.mark.parametrize(
        "url",
        [
            f"{BASE}/9/v/li/5",
            f"{BASE}/9/home",
            f"{BASE}/docs/d-1",
            "https://clickup.com/t/a1",
            "https://app.clickup.com.example.com/t/a1",
            "a1",
        ],
    )
    async def test_other_links(self, server, clickup, url):
        with pytest.raises(ValueError, match="Paste the link of a ClickUp task or doc"):
            await clickup.fetch_all(url)
        assert server.calls == []

    async def test_connection(self, server, clickup):
        server.answers["clickup_get_user"] = [{"username": "Ada"}]
        answer = await clickup.health_check()
        assert answer == {"is_authenticated": "Yes", "message": "Connected as Ada"}
