"""Creating an issue in a connected tool from a task."""

import asyncio
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, Mock, patch

import anyio
import httpx
import pytest

from rhesis.backend.app import models
from rhesis.backend.app.database import get_db_with_tenant_variables
from rhesis.backend.app.services.tool import issues
from rhesis.backend.app.services.tool.rest.config import build_client
from rhesis.backend.app.services.tool.rest.github import GitHubRestClient
from tests.backend._helpers import records_thread
from tests.backend.fixtures.database import AdminSessionLocal

CREATED = {"issue_key": "RHE-7", "issue_url": "https://tracker.example.com/RHE-7"}
METADATA = {"github": {"repository": {"owner": "acme", "repo": "bot"}}, "jira": {"space_key": "QA"}}
CREDENTIALS = {
    "github": {"GITHUB_PERSONAL_ACCESS_TOKEN": "t"},
    "jira": {"JIRA_URL": "https://acme.atlassian.net", "JIRA_USERNAME": "u", "JIRA_API_TOKEN": "t"},
    "linear": {"LINEAR_API_TOKEN": "t"},
}
CLIENTS = {
    "github": GitHubRestClient,
    "jira": build_client("jira", CREDENTIALS["jira"]).__class__,
    "linear": issues.LinearMcpClient,
}


@pytest.fixture
def make_tool(test_db, test_org_id, authenticated_user_id):
    def make(provider: str, metadata: dict | None = None, oauth: dict | None = None):
        lookup = (
            test_db.query(models.TypeLookup)
            .filter_by(
                type_name="ToolProviderType", type_value=provider, organization_id=test_org_id
            )
            .first()
        )
        if lookup is None:
            lookup = models.TypeLookup(
                type_name="ToolProviderType",
                type_value=provider,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )
            test_db.add(lookup)
            test_db.flush()
        tool = models.Tool(
            name=provider,
            tool_provider_type_id=lookup.id,
            credentials=json.dumps(CREDENTIALS[provider]),
            oauth=json.dumps(oauth) if oauth else None,
            tool_metadata=metadata,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(tool)
        test_db.commit()
        return tool

    return make


@pytest.fixture
def make_task(test_db, test_org_id, authenticated_user_id, db_status):
    def make(metadata: dict | None = None):
        task = models.Task(
            title="Refund bug",
            description="Details",
            status_id=db_status.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            task_metadata=metadata,
        )
        test_db.add(task)
        test_db.commit()
        return task

    return make


def _create(client, tool, task, **extra):
    return client.post(f"/tools/{tool.id}/issues", json={"task_id": str(task.id), **extra})


def _metadata(test_db, task) -> dict:
    test_db.expire_all()
    return test_db.get(models.Task, task.id).task_metadata or {}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("provider", "metadata", "asked", "destination"),
    [
        ("linear", None, "team-1", "team-1"),
        ("github", None, "acme/site", "acme/site"),
        # What the connection is limited to wins over the request.
        ("github", METADATA["github"], "acme/site", "acme/bot"),
        ("jira", METADATA["jira"], None, "QA"),
    ],
)
def test_the_task_gets_its_issue(
    authenticated_client, test_db, make_tool, make_task, provider, metadata, asked, destination
):
    tool, task = make_tool(provider, metadata), make_task({"comment_id": "c-1"})
    with patch.object(CLIENTS[provider], "create_issue", AsyncMock(return_value=CREATED)) as create:
        response = _create(authenticated_client, tool, task, destination_id=asked)

    assert response.status_code == 200, response.text
    assert response.json() == CREATED
    assert create.await_args.args[:3] == (destination, "Refund bug", "Details")
    assert create.await_args.args[3].endswith(f"/tasks/{task.id}")
    stored = _metadata(test_db, task)
    assert stored["comment_id"] == "c-1"
    assert stored["issue"] | CREATED == stored["issue"]
    assert stored["issue"]["provider"] == provider


@pytest.mark.integration
@pytest.mark.parametrize("key", ["issue", "jira_issue"])
def test_a_task_gets_only_one_issue(authenticated_client, make_tool, make_task, key):
    tool, task = make_tool("jira", METADATA["jira"]), make_task({key: CREATED})
    with patch.object(CLIENTS["jira"], "create_issue", AsyncMock()) as create:
        response = _create(authenticated_client, tool, task)
    assert response.status_code == 400
    assert "already has an issue" in response.json()["detail"]
    create.assert_not_awaited()


@pytest.mark.integration
def test_read_only_access_asks_for_approval(authenticated_client, make_tool, make_task):
    tool, task = make_tool("linear", oauth={"expires_at": None}), make_task()
    assert authenticated_client.get(f"/tools/{tool.id}").json()["needs_write_approval"] is True
    with patch.object(issues.LinearMcpClient, "create_issue", AsyncMock()) as create:
        response = _create(authenticated_client, tool, task, destination_id="team-1")
    assert response.status_code == 400
    assert response.json()["detail"] == "Approve write access to Linear first."
    create.assert_not_awaited()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("failure", "status", "reason"),
    [
        (ValueError("Issues are turned off in acme/bot."), 400, "turned off"),
        (httpx.ReadTimeout(""), 502, "Check there that no issue was created"),
    ],
)
def test_a_refusal_is_explained_and_changes_nothing(
    authenticated_client, test_db, make_tool, make_task, failure, status, reason
):
    tool, task = make_tool("github", METADATA["github"]), make_task()
    with patch.object(GitHubRestClient, "create_issue", AsyncMock(side_effect=failure)):
        response = _create(authenticated_client, tool, task)
    assert response.status_code == status
    assert reason in response.json()["detail"]
    assert _metadata(test_db, task) == {}


@pytest.mark.integration
def test_a_destination_is_needed(authenticated_client, make_tool, make_task):
    response = _create(authenticated_client, make_tool("github"), make_task())
    assert response.status_code == 400
    assert response.json()["detail"] == "Choose a repository for the issue."


@pytest.mark.integration
def test_a_jira_connection_without_a_project(authenticated_client, make_tool, make_task):
    response = _create(authenticated_client, make_tool("jira"), make_task())
    assert response.status_code == 400
    assert "space_key" in response.json()["detail"]


@pytest.mark.integration
def test_unknown_task_and_tool(authenticated_client, make_tool):
    tool = make_tool("github", METADATA["github"])
    body = {"task_id": str(uuid.uuid4())}
    assert authenticated_client.post(f"/tools/{tool.id}/issues", json=body).status_code == 400
    assert authenticated_client.get(f"/tools/{uuid.uuid4()}/issue-destinations").status_code == 404


@pytest.mark.integration
def test_a_limited_connection_offers_only_its_own_place(authenticated_client, make_tool):
    tool = make_tool("github", METADATA["github"])
    response = authenticated_client.get(f"/tools/{tool.id}/issue-destinations")
    place = {"id": "acme/bot", "name": "acme/bot"}
    assert response.json() == {"label": "Repository", "destinations": [place]}


@pytest.mark.integration
def test_the_older_jira_route_still_works(authenticated_client, test_db, make_tool, make_task):
    def create(tool, task):
        body = {"task_id": str(task.id), "tool_id": str(tool.id)}
        return authenticated_client.post("/tools/jira/create-ticket-from-task", json=body)

    task = make_task()
    with patch.object(CLIENTS["jira"], "create_issue", AsyncMock(return_value=CREATED)):
        response = create(make_tool("jira", METADATA["jira"]), task)
    assert response.json() == {**CREATED, "message": "Jira ticket RHE-7 created successfully"}
    assert _metadata(test_db, task)["jira_issue"]["issue_key"] == "RHE-7"

    assert create(make_tool("github", METADATA["github"]), make_task()).status_code == 400


@pytest.mark.integration
def test_requests_at_the_same_moment_create_one_issue(real_commit_test_db):
    """Each request has its own connection, so the database decides."""
    admin = AdminSessionLocal()
    try:
        org = models.Organization(name=f"issue-race-{uuid.uuid4().hex[:8]}")
        admin.add(org)
        admin.flush()
        status = models.Status(name="Open", organization_id=org.id)
        admin.add(status)
        admin.flush()
        task = models.Task(title="t", organization_id=org.id, status_id=status.id)
        admin.add(task)
        admin.commit()
        org_id, task_id = str(org.id), task.id
    finally:
        admin.close()
    real_commit_test_db.info["_owned_org_ids"].append(org_id)

    created: list = []

    class SlowClient:
        async def create_issue(self, *args):
            created.append(args)
            await anyio.sleep(0.3)  # wide enough for unguarded requests to overlap
            return CREATED

    connection = issues._Connection("linear", SlowClient(), None, False)
    start = threading.Barrier(4)

    def request(_):
        start.wait()
        try:
            with get_db_with_tenant_variables(org_id) as db:
                asyncio.run(
                    issues.create_issue_from_task(
                        db, task_id, "tool", org_id, "", link="l", destination_id="team-1"
                    )
                )
            return "created"
        except ValueError as e:
            return str(e)

    with patch.object(issues, "_connection", return_value=connection):
        with ThreadPoolExecutor(4) as pool:
            answers = sorted(pool.map(request, range(4)))
    refused = "This task already has an issue. Reload the page to see it."
    assert answers == [refused] * 3 + ["created"]
    assert len(created) == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_database_work_stays_off_the_event_loop():
    threads: list = []
    client = AsyncMock()
    client.create_issue.return_value = CREATED
    draft = issues._Draft(issues._Connection("linear", client, None, False), "t", "d")
    with (
        patch.object(issues, "_draft", side_effect=records_thread(threads, draft)),
        patch.object(issues, "_record", side_effect=records_thread(threads)),
    ):
        await issues.create_issue_from_task(
            None, uuid.uuid4(), "tool", "org", "user", link="l", destination_id="team-1"
        )
    assert len(threads) == 2
    assert threading.get_ident() not in threads


TEAM = "teams:\n - id: {id}\n   name: {id}\npage:\n hasMore: {more}\n"
ISSUE_URL = "https://linear.app/acme/issue/RHE-3/refund-bug"


class FakeLinearClient:
    """Linear's MCP server, answering in the shapes seen in a real workspace."""

    def __init__(self, params):
        self.params, self.calls, self.closed = params, [], False
        self.connect_error = None
        self.answers: dict = {
            "CreateIssue": ["issue:\n id: id-3\n title: Refund bug\n identifier: RHE-3\n"],
            "RetrieveEntities": [f"entities:\n -\n  id: id-3\n  url: {ISSUE_URL}\n"],
            "ListTeams": [
                TEAM.format(id="team-1", more="true"),
                TEAM.format(id="team-2", more="false"),
            ],
        }

    async def connect(self):
        if self.connect_error:
            raise ConnectionError(self.connect_error)

    async def disconnect(self):
        self.closed = True

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        answer = self.answers[name].pop(0)
        failed = isinstance(answer, ValueError)
        return Mock(isError=failed, content=[Mock(text=str(answer))])


@pytest.fixture
def linear(monkeypatch):
    made = FakeLinearClient({})

    def make(name, transport, params):
        made.params = params
        return made

    monkeypatch.setattr("rhesis.backend.app.services.tool.rest.mcp_base.MCPClient", make)
    return made


@pytest.mark.unit
@pytest.mark.asyncio
async def test_linear_issue_links_back(linear):
    client = issues.LinearMcpClient.from_token("t", "https://mcp.linear.app/mcp")
    issue = await client.create_issue("team-1", "Refund bug", "Text", "https://r/t")
    assert issue == {"issue_key": "RHE-3", "issue_url": ISSUE_URL}
    assert linear.calls[0] == (
        "CreateIssue",
        {
            "team": {"id": "team-1"},
            "title": "Refund bug",
            "description": "Text\n\n[Open the task in Rhesis](https://r/t)",
        },
    )
    assert linear.closed


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_linear_issue_without_its_address_is_not_lost(linear):
    linear.answers["RetrieveEntities"] = [ValueError("busy")]
    issue = await issues.LinearMcpClient.from_token("t", "u").create_issue(
        "team-1", "Title", "", "l"
    )
    assert issue == {"issue_key": "RHE-3", "issue_url": "https://linear.app/issue/RHE-3"}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_linear_teams_come_from_every_page(linear):
    teams = await issues.LinearMcpClient.from_token("t", "u").list_destinations()
    assert [team.id for team in teams] == ["team-1", "team-2"]
    assert [arguments["skip"] for _, arguments in linear.calls] == [0, 1]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_linear_refusals(linear):
    linear.answers["CreateIssue"] = [ValueError("title is too long")]
    with pytest.raises(ValueError, match="Linear refused the request. title is too long"):
        await issues.LinearMcpClient.from_token("t", "u").create_issue("team-1", "Title", "", "l")
    for error, reason in (("401 Unauthorized", "Reconnect it"), ("timed out", "Try again")):
        linear.connect_error = error
        with pytest.raises(ValueError, match=reason):
            await issues.LinearMcpClient.from_token("t", "u").list_destinations()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("oauth", "path"),
    [
        (None, "/mcp"),
        ({"expires_at": None, "write": True}, "/mcp"),
        ({"expires_at": None}, "/mcp/readonly"),
    ],
)
def test_linear_is_asked_on_the_server_the_access_is_for(
    authenticated_client, make_tool, linear, oauth, path
):
    tool = make_tool("linear", oauth=oauth)
    response = authenticated_client.get(f"/tools/{tool.id}/issue-destinations")
    assert response.json()["label"] == "Team"
    assert linear.params["url"] == f"https://mcp.linear.app{path}"


class FakeGitHub:
    def __init__(self, status=201, body=None):
        self.status, self.body, self.requests = status, body, []

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(self.status, json=self.body)


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        "rhesis.backend.app.services.tool.rest.github.httpx.AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(fake), **kwargs),
    )
    return fake


@pytest.mark.unit
@pytest.mark.asyncio
async def test_github_issue_links_back(github):
    github.body = {"number": 7, "html_url": "https://github.com/acme/bot/issues/7"}
    issue = await GitHubRestClient("t").create_issue("acme/bot", "Title", "Text", "https://r/t")
    assert issue == {"issue_key": "#7", "issue_url": "https://github.com/acme/bot/issues/7"}
    (request,) = github.requests
    assert request.url.path == "/repos/acme/bot/issues"
    assert json.loads(request.content) == {
        "title": "Title",
        "body": "Text\n\n[Open the task in Rhesis](https://r/t)",
    }


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "message", "reason"),
    [
        (401, "", "Invalid GitHub token"),
        (403, "Resource not accessible", "write access to Issues"),
        (403, "You have exceeded a secondary rate limit", "limiting requests"),
        (404, "Not Found", "write access to Issues"),
        (410, "Issues are disabled", "turned off in acme/bot"),
        (422, "title is too long", "title is too long"),
    ],
)
async def test_github_refusals(github, status, message, reason):
    github.status, github.body = status, {"message": message}
    with pytest.raises(ValueError, match=reason):
        await GitHubRestClient("t").create_issue("acme/bot", "Title", "", "l")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_github_error_page(github, monkeypatch):
    monkeypatch.setattr(
        FakeGitHub, "__call__", lambda self, request: httpx.Response(502, text="<html>")
    )
    with pytest.raises(ValueError, match="could not create the issue .502.: no reason given"):
        await GitHubRestClient("t").create_issue("acme/bot", "Title", "", "l")


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("repository", ["acme", "acme/..", "acme/bot/../x", "acme/bot?x=1"])
async def test_github_takes_only_a_repository(github, repository):
    with pytest.raises(ValueError, match="Choose a GitHub repository"):
        await GitHubRestClient("t").create_issue(repository, "Title", "", "l")
    assert github.requests == []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_github_offers_repositories_that_take_issues(github):
    names = {"acme/a": (True, False), "acme/no-issues": (False, False), "acme/old": (True, True)}
    github.status = 200
    github.body = [
        {"full_name": name, "has_issues": has_issues, "archived": archived}
        for name, (has_issues, archived) in names.items()
    ]
    assert [d.id for d in await GitHubRestClient("t").list_destinations()] == ["acme/a"]
