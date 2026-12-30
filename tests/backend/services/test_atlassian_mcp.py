"""Jira and Confluence over a connection approved on Atlassian's page."""

import json
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from rhesis.backend.app.services.tool.mcp.operations import mcp_extract
from rhesis.backend.app.services.tool.providers import get_manifest
from rhesis.backend.app.services.tool.rest import atlassian_mcp
from rhesis.backend.app.services.tool.rest.atlassian_mcp import (
    ATLASSIAN_MCP_URL,
    ConfluenceMcpClient,
    JiraMcpClient,
)
from rhesis.backend.app.services.tool.rest.config import build_client
from rhesis.backend.app.services.tool.rest.confluence import ConfluenceRestClient
from rhesis.backend.app.services.tool.rest.jira import JiraRestClient
from rhesis.sdk.agents.mcp import MCPClientFactory

pytestmark = pytest.mark.unit

HOST = "acme.atlassian.net"
SITE = {"id": "site-1", "url": f"https://{HOST}"}
NOT_FOUND = {"error": True, "message": "404", "statusCode": 404}


def _page(page_id: str, title: str, kind: str = "page") -> dict:
    return {"id": page_id, "type": kind, "title": title, "body": {"value": f"# {title}"}}


def _item(page_id: str, title: str, kind: str = "page", status: str = "current", depth: int = 1):
    return {"id": page_id, "title": title, "type": kind, "status": status, "depth": depth}


class FakeAtlassian:
    """Atlassian's server: answers by tool or operation name; a list is used up in order."""

    def __init__(self):
        self.sites = [SITE]
        self.sites_status = 200
        self.answers = {}
        self.pages: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.client = MagicMock(
            connect=AsyncMock(),
            disconnect=AsyncMock(),
            call_tool=self.call_tool,
            transport_type="http",
            transport_params={"headers": {"Authorization": "Bearer t"}},
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url == "https://api.atlassian.com/oauth/token/accessible-resources"
        assert request.headers["Authorization"] == "Bearer t"
        return httpx.Response(self.sites_status, json=self.sites)

    async def call_tool(self, tool, arguments):
        name = arguments["name"] if tool == "executeRead" else tool
        inputs = arguments["inputs"] if tool == "executeRead" else arguments
        assert arguments["cloudId"] in ("site-1", HOST, "site-2", "other.atlassian.net")
        self.calls.append((name, inputs))
        if name == "getConfluenceContent":
            wanted = inputs.get("contentId") or inputs["contentUrl"].split("/pages/")[1]
            answer = self.pages.get(wanted.split("/")[0], NOT_FOUND)
        else:
            answer = self.answers[name]
            if isinstance(answer, list):
                answer = answer.pop(0)
        refused = answer.get("error") is True
        text = json.dumps(answer if refused else {"data": answer})
        return SimpleNamespace(isError=refused, content=[SimpleNamespace(text=text)])

    def called(self, name: str) -> list[dict]:
        return [inputs for tool, inputs in self.calls if tool == name]


@pytest.fixture
def atlassian(monkeypatch):
    fake = FakeAtlassian()
    http = partial(httpx.AsyncClient, transport=httpx.MockTransport(fake.handle))
    monkeypatch.setattr(atlassian_mcp.httpx, "AsyncClient", http)
    return fake


@pytest.fixture
def jira(atlassian):
    atlassian.answers["listJiraProjectIssueTypesMetadata"] = {
        "issueTypes": [{"name": "Epic", "subtask": False}, {"name": "Task", "subtask": False}]
    }
    atlassian.answers["createJiraIssue"] = {"id": "1", "key": "PAY-7"}
    return JiraMcpClient(atlassian.client)


@pytest.fixture
def confluence(atlassian):
    return ConfluenceMcpClient(atlassian.client)


@pytest.mark.parametrize(
    "provider, approved, pasted",
    [
        ("jira", JiraMcpClient, JiraRestClient),
        ("confluence", ConfluenceMcpClient, ConfluenceRestClient),
    ],
)
def test_the_kind_of_token_picks_the_client(provider, approved, pasted):
    assert isinstance(build_client(provider, {f"{provider.upper()}_ACCESS_TOKEN": "t"}), approved)
    with patch(f"rhesis.backend.app.services.tool.rest.{provider}.validate_base_url"):
        url = {f"{provider.upper()}_URL": f"https://{HOST}"}
        assert isinstance(build_client(provider, url), pasted)


@pytest.mark.parametrize("provider", ["jira", "confluence"])
def test_the_token_is_for_the_server_it_is_sent_to(provider):
    assert get_manifest(provider).oauth.resource == ATLASSIAN_MCP_URL
    config = MCPClientFactory.from_provider(provider, {f"{provider.upper()}_ACCESS_TOKEN": "t"})
    assert config.config_dict["mcpServers"][provider]["url"] == ATLASSIAN_MCP_URL


@pytest.mark.asyncio
class TestConnection:
    async def test_names_the_sites(self, atlassian, jira):
        atlassian.answers["listJiraProjects"] = {"values": [], "isLast": True}
        assert await jira.health_check() == {
            "is_authenticated": "Yes",
            "message": f"Connected to {HOST}",
        }

    async def test_a_site_without_the_product(self, atlassian, confluence):
        atlassian.answers["listConfluenceSpaces"] = NOT_FOUND
        answer = await confluence.health_check()
        assert answer["is_authenticated"] == "No"
        assert "does not have Confluence" in answer["message"]

    @pytest.mark.parametrize(
        "reason, words", [("401 Unauthorized", "Atlassian admin"), ("timed out", "Try again")]
    )
    async def test_a_refused_connection_says_what_to_do(self, atlassian, jira, reason, words):
        atlassian.client.connect.side_effect = ConnectionError(reason)
        answer = await jira.health_check()
        assert answer["is_authenticated"] == "No"
        assert words in answer["message"]

    async def test_access_that_ends_after_connecting(self, atlassian, jira):
        atlassian.sites_status = 401
        answer = await jira.health_check()
        assert "Reconnect it" in answer["message"]
        atlassian.client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
class TestJira:
    async def test_lists_every_project(self, atlassian, jira):
        atlassian.answers["listJiraProjects"] = [
            {"values": [{"key": "PAY", "name": "Payments"}], "isLast": False},
            {"values": [{"key": "OPS", "name": "Operations"}], "isLast": True},
        ]
        found = await jira.list_destinations()
        assert [(d.id, d.name) for d in found] == [
            ("site-1/PAY", "Payments (PAY)"),
            ("site-1/OPS", "Operations (OPS)"),
        ]
        assert [call["startAt"] for call in atlassian.called("listJiraProjects")] == [0, 1]

    async def test_names_the_site_when_there_are_several(self, atlassian, jira):
        atlassian.sites.append({"id": "site-2", "url": "https://other.atlassian.net"})
        project = {"values": [{"key": "PAY", "name": "Payments"}], "isLast": True}
        atlassian.answers["listJiraProjects"] = [project, project]
        assert [d.name for d in await jira.list_destinations()] == [
            f"Payments (PAY, {HOST})",
            "Payments (PAY, other.atlassian.net)",
        ]

    async def test_creates_an_issue_with_a_link_back(self, atlassian, jira):
        issue = await jira.create_issue("site-1/PAY", "Title", "Text", "https://app/tasks/1")
        assert issue == {"issue_key": "PAY-7", "issue_url": f"https://{HOST}/browse/PAY-7"}
        (sent,) = atlassian.called("createJiraIssue")
        assert (sent["cloudId"], sent["projectKey"], sent["issueType"]) == ("site-1", "PAY", "Task")
        assert sent["description"] == "Text\n\n[Open the task in Rhesis](https://app/tasks/1)"

    @pytest.mark.parametrize(
        "names, chosen", [(["Epic", "Aufgabe"], "Aufgabe"), (["Epic"], "Epic"), ([], "Task")]
    )
    async def test_a_project_without_tasks(self, atlassian, jira, names, chosen):
        kinds = [{"name": "Subtask", "subtask": True}]
        kinds += [{"name": name, "subtask": False} for name in names]
        atlassian.answers["listJiraProjectIssueTypesMetadata"] = {"issueTypes": kinds}
        await jira.create_issue("site-1/PAY", "Title", "", "l")
        assert atlassian.called("createJiraIssue")[0]["issueType"] == chosen

    async def test_a_refusal_that_looks_like_a_success(self, atlassian, jira):
        atlassian.answers["createJiraIssue"] = {
            "error": "CREATE_FAILED",
            "status": 400,
            "problems": [{"field": "summary", "reason": "The title is too long."}],
        }
        with pytest.raises(ValueError, match="Jira refused the request. The title is too long."):
            await jira.create_issue("site-1/PAY", "Title", "", "l")

    async def test_a_connection_lost_while_creating(self, atlassian, jira):
        answer = atlassian.client.call_tool

        async def call_tool(tool, arguments):
            if tool == "createJiraIssue":
                raise ConnectionError("502 Bad Gateway")
            return await answer(tool, arguments)

        atlassian.client.call_tool = call_tool
        with pytest.raises(ValueError, match="Check there that it was not created"):
            await jira.create_issue("site-1/PAY", "Title", "", "l")

    async def test_an_unknown_project(self, atlassian, jira):
        atlassian.answers["listJiraProjectIssueTypesMetadata"] = NOT_FOUND
        with pytest.raises(ValueError, match="Jira has no project NOPE"):
            await jira.create_issue("site-1/NOPE", "Title", "", "l")

    @pytest.mark.parametrize("destination", ["PAY", "site-1/", "elsewhere/PAY"])
    async def test_a_place_that_is_not_from_the_list(self, atlassian, jira, destination):
        with pytest.raises(ValueError, match="Choose a project from the list"):
            await jira.create_issue(destination, "Title", "", "l")
        assert not atlassian.called("createJiraIssue")


@pytest.mark.asyncio
class TestConfluence:
    URL = f"https://{HOST}/wiki/spaces/HR/pages/10/Refunds"

    @pytest.fixture(autouse=True)
    def page(self, atlassian):
        atlassian.pages["10"] = _page("10", "Refunds")

    async def test_reads_a_page(self, atlassian, confluence):
        (source,) = await confluence.fetch_all(f"{self.URL}?focusedCommentId=3")
        assert (source.id, source.title, source.content) == ("10", "Refunds", "# Refunds")
        assert source.url == f"https://{HOST}/wiki/pages/viewpage.action?pageId=10"
        assert atlassian.called("getConfluenceContent")[0]["contentUrl"] == self.URL
        atlassian.client.disconnect.assert_awaited_once()

    async def test_an_imported_page_can_be_read_again(self, confluence):
        (source,) = await confluence.fetch_all(self.URL)
        assert await confluence.fetch_all(source.url) == [source]

    async def test_reads_the_pages_below(self, atlassian, confluence):
        atlassian.pages |= {"11": _page("11", "Late"), "13": _page("13", "Deep")}
        atlassian.answers["getConfluenceContentDescendants"] = [
            {
                "results": [
                    _item("11", "Late", depth=10),
                    _item("12", "Unfinished", status="draft"),
                    _item("20", "Folder", "folder"),
                ],
                "_links": {"next": "/wiki/x?limit=1&cursor=abc%3D"},
            },
            {
                "results": [_item("21", "Sketch", "whiteboard"), _item("22", "Gone")],
                "_links": {},
            },
            {"results": [_item("13", "Deep")], "_links": {}},
        ]
        sources = await confluence.fetch_all(self.URL, include_children=True)
        assert [s.title for s in sources] == ["Refunds", "Late", "Deep"]
        assert [(s.title, s.reason) for s in sources[0].skipped] == [
            ("Sketch", "Only pages are imported."),
            (
                "Gone",
                "Confluence has no published page at this link, or you cannot open it.",
            ),
        ]
        asked = atlassian.called("getConfluenceContentDescendants")
        # The next page of the list, then what lies below its last level.
        assert [(c["contentId"], c.get("cursor")) for c in asked] == [
            ("10", None),
            ("10", "abc="),
            ("11", None),
        ]

    @pytest.mark.parametrize("ending", ["", "/", "/overview", "/overview?homepageId=10"])
    async def test_a_space_stands_for_its_home_page(self, atlassian, confluence, ending):
        atlassian.answers["listConfluenceSpaces"] = {"results": [{"homepageId": "10"}]}
        (source,) = await confluence.fetch_all(f"https://{HOST}/wiki/spaces/HR{ending}")
        assert source.title == "Refunds"

    @pytest.mark.parametrize(
        "url, words",
        [
            (f"https://{HOST}/wiki/spaces/HR/pages/99/Draft", "no published page"),
            (f"https://{HOST}/browse/PAY-1", "Paste the link"),
            ("10", "Paste the link"),
            ("https://other.atlassian.net/wiki/spaces/A/pages/1/B", "no access to Confluence on"),
        ],
    )
    async def test_a_link_it_cannot_read(self, confluence, url, words):
        with pytest.raises(ValueError, match=words):
            await confluence.fetch_all(url)

    async def test_something_that_is_not_a_page(self, atlassian, confluence):
        atlassian.pages["10"] = _page("10", "Sketch", "whiteboard")
        with pytest.raises(ValueError, match="Paste the link of a Confluence page"):
            await confluence.fetch_all(self.URL)

    async def test_an_import_needs_no_model(self, atlassian):
        operations = "rhesis.backend.app.services.tool.mcp.operations."
        resolved = (atlassian.client, "confluence", None)
        with (
            patch(operations + "_resolve_tool_client", return_value=resolved),
            patch(operations + "_run_mcp_agent") as agent,
        ):
            sources = await mcp_extract("tool", self.URL, "org", "user")
        assert [s.title for s in sources] == ["Refunds"]
        agent.assert_not_called()
