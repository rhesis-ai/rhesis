"""GitLab.com connections approved on GitLab's page. The answers are shaped like its server's."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.app.services.tool.exceptions import ToolConfigurationError
from rhesis.backend.app.services.tool.mcp import operations
from rhesis.backend.app.services.tool.rest.config import build_client
from rhesis.backend.app.services.tool.rest.gitlab_mcp import GitLabMcpClient
from rhesis.sdk.agents.mcp import MCPClientFactory

PROJECT = "group/sub/app"
BASE = f"https://gitlab.com/{PROJECT}/-"
LAST_PAGE = {"hasNextPage": False, "endCursor": "z"}


class Refused(str):
    """An answer GitLab marks as an error."""


class FakeGitLab:
    """GitLab's server: answers each tool from its list, in order."""

    def __init__(self):
        self.answers: dict[str, list] = {}
        self.calls: list[tuple[str, dict]] = []
        self.client = MagicMock(
            connect=AsyncMock(),
            disconnect=AsyncMock(),
            call_tool=self.call_tool,
            transport_type="http",
        )

    async def call_tool(self, tool, arguments):
        self.calls.append((tool, dict(arguments)))
        answer = self.answers[tool].pop(0)
        if isinstance(answer, Exception):
            raise answer
        refused = isinstance(answer, Refused)
        text = str(answer) if refused else json.dumps(answer)
        return SimpleNamespace(isError=refused, content=[SimpleNamespace(text=text)])


@pytest.fixture
def server():
    return FakeGitLab()


@pytest.fixture
def gitlab(server):
    return GitLabMcpClient(server.client)


def _note(body: str, **extra) -> dict:
    return {"body": body, "system": False, "internal": False, "author": {"name": "Ada"}, **extra}


def _notes(*nodes: dict, page: dict = LAST_PAGE) -> dict:
    return {"nodes": list(nodes), "pageInfo": page}


def _issue(notes: dict) -> dict:
    return {
        "id": "gid://gitlab/WorkItem/7",
        "title": "Refunds",
        "description": "Within **30 days**.\n",
        "webUrl": f"{BASE}/work_items/1",
        "features": {"notes": {"notes": notes}},
    }


def _wiki(content: str, end: int, total: int, instruction: str | None = None) -> dict:
    return {
        "title": "Home",
        "slug": "home",
        "webUrl": f"{BASE}/wikis/home",
        "content": content,
        # GitLab says so on the last part of a long page as well.
        "metadata": {"total_lines": total, "returned_lines": {"end": end}, "truncated": True},
        **({"system_instruction": instruction} if instruction else {}),
    }


def test_imports_cannot_write():
    credentials = {"GITLAB_ACCESS_TOKEN": "t"}
    client = MCPClientFactory.from_provider("gitlab", credentials).create_client("gitlab")
    headers = client.transport_params["headers"]
    assert headers["Authorization"] == "Bearer t"
    assert headers["X-Gitlab-Mcp-Server-Read-Only"] == "true"
    # GitLab leaves its wiki tools out unless they are asked for.
    assert "wikis" in headers["X-Gitlab-Enabled-Mcp-Server-Toolsets"]


def test_a_pasted_token_cannot_create_issues():
    assert isinstance(build_client("gitlab", {"GITLAB_ACCESS_TOKEN": "t"}), GitLabMcpClient)
    with pytest.raises(ToolConfigurationError, match="approved on GitLab.com"):
        build_client("gitlab", {"GITLAB_PERSONAL_ACCESS_TOKEN": "t"})


@pytest.mark.asyncio
class TestImport:
    async def test_an_issue_with_all_its_comments(self, server, gitlab):
        server.answers["get_work_item"] = [
            _issue(
                _notes(
                    _note("set status to **To do**", system=True),
                    _note("First"),
                    page={"hasNextPage": True, "endCursor": "c1"},
                )
            ),
            _issue(_notes(_note("For members only", internal=True), _note("Last", author=None))),
        ]
        (source,) = await gitlab.fetch_all(f" {BASE}/issues/1?x=1#note_3 ")
        assert source.content == (
            "# Refunds\n\nWithin **30 days**.\n\n## Comments\n\n**Ada:** First\n\n**Unknown:** Last"
        )
        assert (source.title, source.url) == ("Refunds", f"{BASE}/work_items/1")
        first, second = (arguments for _, arguments in server.calls)
        assert first["url"] == f"{BASE}/issues/1"
        assert "notes_after" not in first and second["notes_after"] == "c1"
        server.client.disconnect.assert_awaited_once()

    async def test_a_merge_request(self, server, gitlab):
        server.answers["get_merge_request"] = [
            {
                "id": "gid://gitlab/MergeRequest/9",
                "title": "Add refunds",
                "description": None,
                "webUrl": f"{BASE}/merge_requests/2",
                "notes": _notes(),
            }
        ]
        (source,) = await gitlab.fetch_all(f"{BASE}/merge_requests/2/diffs")
        assert source.content == "# Add refunds"
        assert server.calls[0][1]["url"] == f"{BASE}/merge_requests/2"

    @pytest.mark.parametrize(
        "url, asked",
        [
            (f"{BASE}/wikis", {"project_id": PROJECT, "slug": "home"}),
            (f"{BASE}/wikis/a/b%20c", {"project_id": PROJECT, "slug": "a/b c"}),
            (
                "https://gitlab.com/groups/group/sub/-/wikis/home",
                {"group_id": "group/sub", "slug": "home"},
            ),
        ],
    )
    async def test_a_wiki_page(self, server, gitlab, url, asked):
        server.answers["get_wiki_page"] = [_wiki("Hello", 1, 1)]
        (source,) = await gitlab.fetch_all(url)
        assert (source.title, source.content) == ("Home", "Hello")
        assert asked.items() <= server.calls[0][1].items()

    async def test_a_long_wiki_page_is_read_to_its_end(self, server, gitlab):
        server.answers["get_wiki_page"] = [
            _wiki("one\n", 1, 3, 'Remaining lines: 2. Call again with {"offset": 1, "limit": 9}.'),
            _wiki("tw", 2, 3, 'Line 2 was cut. Use {"offset": 1, "line_byte_offset": 2}.'),
            _wiki("o\nthree", 3, 3),
        ]
        (source,) = await gitlab.fetch_all(f"{BASE}/wikis/home")
        assert source.content == "one\ntwo\nthree"
        places = [(c.get("offset"), c.get("line_byte_offset")) for _, c in server.calls]
        assert places == [(None, None), (1, 0), (1, 2)]

    @pytest.mark.parametrize("instruction", [None, 'Again with {"offset": 0}.'])
    async def test_a_cut_page_is_not_saved(self, server, gitlab, instruction):
        server.answers["get_wiki_page"] = [_wiki("one\n", 1, 3, instruction)]
        with pytest.raises(ValueError, match="did not return the whole page"):
            await gitlab.fetch_all(f"{BASE}/wikis/home")

    @pytest.mark.parametrize(
        "url",
        [
            f"https://gitlab.com/{PROJECT}",
            f"{BASE}/issues",
            f"{BASE}/issues/12abc",
            "https://gitlab.example.com/a/b/-/issues/1",
            "not a link",
        ],
    )
    async def test_other_links(self, server, gitlab, url):
        with pytest.raises(ValueError, match="Paste the link of a GitLab.com issue"):
            await gitlab.fetch_all(url)
        assert server.calls == []

    async def test_something_that_is_not_there(self, server, gitlab):
        server.answers["get_work_item"] = [
            Refused("Tool execution failed: Work item #9 not found or inaccessible")
        ]
        with pytest.raises(ValueError, match="nothing at this link, or you cannot open it"):
            await gitlab.fetch_all(f"{BASE}/issues/9")


@pytest.mark.asyncio
@pytest.mark.parametrize("transport, direct", [("http", True), ("stdio", False)])
async def test_only_an_approved_connection_skips_the_model(server, transport, direct):
    server.client.transport_type = transport
    server.answers = {
        "get_work_item": [_issue(_notes())],
        "list_projects": [{"nodes": [], "pageInfo": LAST_PAGE}],
    }
    answer = {"success": True, "final_answer": "[]"}
    with (
        patch.object(
            operations, "_resolve_tool_client", return_value=(server.client, "gitlab", None)
        ),
        patch.object(operations, "_run_mcp_agent", AsyncMock(return_value=answer)) as agent,
    ):
        await operations.mcp_extract("tool", f"{BASE}/issues/1", "org", "user")
        await operations.mcp_health_check("org", "user", tool_id="tool")
    assert agent.await_count == (0 if direct else 2)


@pytest.mark.asyncio
class TestConnection:
    async def test_works(self, server, gitlab):
        server.answers["list_projects"] = [{"nodes": [], "pageInfo": LAST_PAGE}]
        # Called like every other client in rest/health.py.
        assert (await gitlab.health_check(tool_metadata=None))["is_authenticated"] == "Yes"

    @pytest.mark.parametrize(
        "error, words", [("401 Unauthorized", "Reconnect it"), ("502 Bad Gateway", "Try again")]
    )
    async def test_fails(self, server, gitlab, error, words):
        server.client.connect.side_effect = ConnectionError(error)
        answer = await gitlab.health_check()
        assert answer["is_authenticated"] == "No"
        assert words in answer["message"]


@pytest.mark.asyncio
class TestIssues:
    CREATED = {"iid": "7", "web_url": f"{BASE}/work_items/7"}

    async def test_lists_every_project(self, server, gitlab):
        server.answers["list_projects"] = [
            {"nodes": [{"fullPath": "a/b"}], "pageInfo": {"hasNextPage": True, "endCursor": "c"}},
            {"nodes": [{"fullPath": PROJECT}], "pageInfo": LAST_PAGE},
        ]
        assert [place.id for place in await gitlab.list_destinations()] == ["a/b", PROJECT]
        assert server.calls[1][1]["after"] == "c"

    async def test_a_connection_limited_to_one_project(self, gitlab):
        limited = gitlab.configured_destination({"project": {"namespace": PROJECT}})
        assert limited.id == PROJECT
        assert gitlab.configured_destination({}) is None

    async def test_creates_an_issue(self, server, gitlab):
        server.answers["save_work_item"] = [self.CREATED]
        issue = await gitlab.create_issue(PROJECT, "Title", "Run:\n/close\n  /etc", "https://r/t")
        assert issue == {"issue_key": "#7", "issue_url": f"{BASE}/work_items/7"}
        sent = server.calls[0][1]
        assert (sent["project_id"], sent["type_name"], sent["title"]) == (PROJECT, "Issue", "Title")
        # GitLab refuses lines that start with a slash.
        assert sent["description"] == (
            "Run:\n\\/close\n  \\/etc\n\n[Open the task in Rhesis](https://r/t)"
        )

    @pytest.mark.parametrize(
        "answer, words",
        [
            (
                Refused("Title is too long (maximum is 255 characters)"),
                "refused the request. Title is too long",
            ),
            (
                Refused("Tool execution failed: Project 'x' not found or inaccessible"),
                f"GitLab has no project {PROJECT}, or you cannot create issues in it",
            ),
            (ConnectionError("502 Bad Gateway"), "Check there that it was not created"),
        ],
    )
    async def test_refusals(self, server, gitlab, answer, words):
        server.answers["save_work_item"] = [answer]
        with pytest.raises(ValueError, match=words):
            await gitlab.create_issue(PROJECT, "Title", "", "l")
