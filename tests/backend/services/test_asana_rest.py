"""Importing from Asana. The answers are shaped like its API's."""

import json

import httpx
import pytest

from rhesis.backend.app.services.tool.rest import asana
from rhesis.backend.app.services.tool.rest.asana import AsanaRestClient
from rhesis.backend.app.services.tool.rest.config import build_client

BASE = "https://app.asana.com"


class FakeAsana:
    """Answers each path from its list, in order. A number is a refusal."""

    def __init__(self):
        self.answers: dict[str, list] = {}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers[request.url.path.removeprefix("/api/1.0")].pop(0)
        if isinstance(answer, int):
            return httpx.Response(answer, json={"errors": [{"message": "no"}]})
        return httpx.Response(200, content=json.dumps(answer))

    def task(self, task: dict, subtasks: tuple = (), comments: tuple = ()):
        path = f"/tasks/{task['gid']}"
        self.answers[path] = [{"data": task}]
        self.answers[f"{path}/subtasks"] = [{"data": list(subtasks), "next_page": None}]
        self.answers[f"{path}/stories"] = [{"data": list(comments), "next_page": None}]


@pytest.fixture
def server(monkeypatch):
    fake = FakeAsana()
    monkeypatch.setattr(
        AsanaRestClient,
        "_http",
        lambda self: httpx.AsyncClient(headers=self._headers, transport=httpx.MockTransport(fake)),
    )
    return fake


def _task(gid: str = "2", **extra) -> dict:
    return {
        "gid": gid,
        "name": f"Task {gid}",
        "completed": False,
        "html_notes": "<body></body>",
        "permalink_url": f"{BASE}/1/9/task/{gid}",
        "workspace": {"gid": "9"},
        **extra,
    }


_PROJECT = {
    "gid": "1",
    "name": "Refunds",
    "html_notes": "<body>All of them.</body>",
    "permalink_url": f"{BASE}/1/9/project/1",
    "workspace": {"gid": "9"},
}


@pytest.mark.asyncio
class TestTasks:
    async def test_everything_in_a_task(self, server):
        task = _task(
            html_notes=(
                "<body><h1>Policy</h1>Within <strong>30 days</strong>.\nNo longer.\n\n"
                "<ul><li>Unused<ul><li>With receipt</li></ul></li></ul>"
                "<table><tr><td>Day</td><td>Refund</td></tr><tr><td>14</td><td>Yes</td></tr>"
                '</table><pre>a = 1\nb = 2</pre><img src="https://gone.example">'
                '<a href="https://docs.rhesis.ai">Docs</a></body>'
            ),
            completed=True,
            due_on="2027-01-15",
            assignee={"name": "Ada"},
            tags=[{"name": "money"}, {"name": "bot"}],
            memberships=[{"project": {"name": "Refunds"}, "section": {"name": "Doing"}}],
            custom_fields=[
                {"name": "Priority", "display_value": "High"},
                {"name": "Empty", "display_value": None},
            ],
        )
        subtasks = (
            {"name": "Legal", "completed": True, "permalink_url": f"{BASE}/1/9/task/3"},
            {"name": "Text", "completed": False, "permalink_url": f"{BASE}/1/9/task/4"},
        )
        comments = (
            {"html_text": "<body>In <em>every</em> chat</body>", "created_by": {"name": "Ada"}},
            {"html_text": "<body>Yes</body>", "created_by": None},
        )
        server.task(task, subtasks, comments)
        (source,) = await AsanaRestClient("t").fetch_all(f" {BASE}/0/1/2/f ")
        assert source.content == (
            "# Task 2\n\n"
            "- **Status:** Completed\n- **Assignee:** Ada\n- **Due:** 2027-01-15\n"
            "- **Projects:** Refunds / Doing\n- **Tags:** money, bot\n- **Priority:** High\n\n"
            "# Policy\n\nWithin **30 days**.  \nNo longer.  \n  \n\n"
            "- Unused\n  - With receipt\n\n"
            "| Day | Refund |\n| --- | --- |\n| 14 | Yes |\n\n"
            "```\na = 1\nb = 2\n```\n\n[Docs](https://docs.rhesis.ai)\n\n"
            f"## Subtasks\n\n- [x] [Legal]({BASE}/1/9/task/3)\n- [ ] [Text]({BASE}/1/9/task/4)\n\n"
            "## Comments\n\n**Ada:** In *every* chat\n\n**Unknown:** Yes"
        )
        assert (source.id, source.title) == ("2", "Task 2")
        assert source.url == task["permalink_url"]
        assert server.requests[0].headers["Authorization"] == "Bearer t"
        stories = next(r for r in server.requests if r.url.path.endswith("/stories"))
        assert stories.url.params["resource_subtype"] == "comment_added"

    @pytest.mark.parametrize(
        "path",
        [
            "0/1/2",
            "0/0/2/f",
            "0/home/9/2",
            "1/9/project/1/task/2",
            "1/9/project/1/task/2/comment/7?focus=true",
            "1/9/task/2",
        ],
    )
    async def test_every_kind_of_link(self, server, path):
        server.task(_task())
        (source,) = await AsanaRestClient("t").fetch_all(f"{BASE}/{path}")
        assert source.content == "# Task 2\n\n- **Status:** Open"


@pytest.mark.asyncio
class TestProjects:
    @pytest.mark.parametrize("path", ["0/1", "0/1/list", "1/9/project/1", "1/9/project/1/list/5"])
    async def test_all_tasks_page_by_page(self, server, path):
        server.answers["/projects/1"] = [{"data": _PROJECT}]
        server.answers["/projects/1/tasks"] = [
            {"data": [_task("2")], "next_page": {"offset": "more"}},
            {"data": [_task("3", html_notes="<body>Text</body>")], "next_page": None},
        ]
        (source,) = await AsanaRestClient("t").fetch_all(f"{BASE}/{path}")
        assert source.content == (
            "# Refunds\n\nAll of them.\n\n"
            f"## [Task 2]({BASE}/1/9/task/2)\n\n- **Status:** Open\n\n"
            f"## [Task 3]({BASE}/1/9/task/3)\n\n- **Status:** Open\n\nText"
        )
        assert server.requests[-1].url.params["offset"] == "more"

    @pytest.mark.parametrize("more, refused", [(None, False), ({"offset": "more"}, True)])
    async def test_a_very_large_project(self, server, monkeypatch, more, refused):
        monkeypatch.setattr(asana, "MAX_PROJECT_TASKS", 1)
        server.answers["/projects/1"] = [{"data": _PROJECT}]
        server.answers["/projects/1/tasks"] = [{"data": [_task()], "next_page": more}]
        client = AsanaRestClient("t")
        if not refused:
            assert await client.fetch_all(f"{BASE}/0/1")
            return
        with pytest.raises(ValueError, match="more than 1 tasks"):
            await client.fetch_all(f"{BASE}/0/1")


@pytest.mark.asyncio
class TestRefusals:
    @pytest.mark.parametrize(
        "status, message",
        [
            (401, "does not accept this token"),
            (403, "nothing at this link"),
            (404, "nothing at this link"),
            (429, "limiting requests"),
        ],
    )
    async def test_messages(self, server, status, message):
        server.answers["/tasks/2"] = [status]
        with pytest.raises(ValueError, match=message):
            await AsanaRestClient("t").fetch_all(f"{BASE}/0/1/2")

    @pytest.mark.parametrize(
        "url",
        [f"{BASE}/1/9/home", f"{BASE}/0/home", "https://asana.com/0/1/2", "2"],
    )
    async def test_other_links(self, server, url):
        with pytest.raises(ValueError, match="Paste the link of an Asana task or project"):
            await AsanaRestClient("t").fetch_all(url)
        assert server.requests == []

    @pytest.mark.parametrize("path", ["0/1/2", "0/1"])
    async def test_a_connection_limited_to_another_workspace(self, server, path):
        server.answers = {
            "/tasks/2": [{"data": _task(workspace=None)}],
            "/projects/1": [{"data": _PROJECT}],
        }
        client = build_client("asana", {"ASANA_ACCESS_TOKEN": "t"}, {"workspace_gid": " 8 "})
        with pytest.raises(ValueError, match="only imports from workspace 8"):
            await client.fetch_all(f"{BASE}/{path}")


@pytest.mark.asyncio
class TestConnection:
    @pytest.mark.parametrize(
        "metadata, ok, message",
        [
            (None, "Yes", "Connected as Ada"),
            ({"workspace_gid": "9"}, "Yes", "Connected as Ada; workspace Acme"),
            ({"workspace_gid": "8"}, "No", "This token cannot open the workspace 8."),
        ],
    )
    async def test_who_and_where(self, server, metadata, ok, message):
        me = {"name": "Ada", "workspaces": [{"gid": "9", "name": "Acme"}]}
        server.answers["/users/me"] = [{"data": me}]
        answer = await AsanaRestClient("t").health_check(metadata)
        assert answer == {"is_authenticated": ok, "message": message}

    async def test_a_token_that_no_longer_works(self, server):
        server.answers["/users/me"] = [401]
        answer = await AsanaRestClient("t").health_check()
        assert answer["is_authenticated"] == "No"
        assert "does not accept this token" in answer["message"]
