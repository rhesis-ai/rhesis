"""Asana REST API client. Reads tasks and projects from their links."""

import asyncio
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx
from markdownify import markdownify

from rhesis.backend.app.services.tool.rest.mcp_base import comment_markdown
from rhesis.backend.app.services.tool.rest.schemas import FetchedSource

_API = "https://app.asana.com/api/1.0"
#: More would make a source nobody can work with.
MAX_PROJECT_TASKS = 500
#: The most Asana returns at once.
_PAGE = 100

# /1/<workspace>/project/<project>/task/<task>, and the older /0/<project>/<task>.
_TASK_LINK = re.compile(r"/(?:1/.*?/task|0/(?:[a-z_]+/)?[\w-]+)/(?P<gid>\d+)(?:/.*)?")
_PROJECT_LINK = re.compile(r"/(?:1/\d+/project|0)/(?P<gid>\d+)(?:/.*)?")
_WRONG_LINK = "Paste the link of an Asana task or project."

_TASK_FIELDS = (
    "name,html_notes,completed,due_on,permalink_url,workspace.gid,assignee.name,tags.name,"
    "custom_fields.name,custom_fields.display_value,"
    "memberships.project.name,memberships.section.name"
)


class AsanaRestClient:
    """Reads Asana as the person who created the token."""

    def __init__(self, token: str, workspace_gid: Optional[str] = None):
        self._workspace_gid = workspace_gid
        self._headers = {"Authorization": f"Bearer {token}"}

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(headers=self._headers, timeout=30)

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        workspace_gid = ((tool_metadata or {}).get("workspace_gid") or "").strip()
        async with self._http() as http:
            try:
                me = (await _get(http, "/users/me", "name,workspaces.gid,workspaces.name"))["data"]
            except ValueError as e:
                return {"is_authenticated": "No", "message": str(e)}
        message = f"Connected as {me['name']}"
        if workspace_gid:
            names = {w["gid"]: w["name"] for w in me["workspaces"]}
            if workspace_gid not in names:
                return {
                    "is_authenticated": "No",
                    "message": f"This token cannot open the workspace {workspace_gid}.",
                }
            message += f"; workspace {names[workspace_gid]}"
        return {"is_authenticated": "Yes", "message": message}

    async def fetch_all(self, url: str, include_children: bool = False) -> List[FetchedSource]:
        """The task or project at *url*. A project comes with all its tasks.

        Raises:
            ValueError: If the link is not one of those, or Asana does not return it.
        """
        parts = urlsplit(url.strip())
        task = _TASK_LINK.fullmatch(parts.path)
        project = _PROJECT_LINK.fullmatch(parts.path)
        if parts.hostname != "app.asana.com" or not (task or project):
            raise ValueError(_WRONG_LINK)
        async with self._http() as http:
            if task:
                return [await self._task(http, task["gid"])]
            return [await self._project(http, project["gid"])]

    def _check_workspace(self, item: Dict[str, Any]) -> None:
        workspace_gid = (item.get("workspace") or {}).get("gid")
        if self._workspace_gid and workspace_gid != self._workspace_gid:
            raise ValueError(f"This connection only imports from workspace {self._workspace_gid}.")

    async def _task(self, http: httpx.AsyncClient, gid: str) -> FetchedSource:
        task = (await _get(http, f"/tasks/{gid}", _TASK_FIELDS))["data"]
        self._check_workspace(task)
        subtasks, comments = await asyncio.gather(
            _all(http, f"/tasks/{gid}/subtasks", "name,completed,permalink_url"),
            _all(
                http,
                f"/tasks/{gid}/stories",
                "html_text,created_by.name",
                resource_subtype="comment_added",
            ),
        )
        parts = [f"# {task['name']}", _task_text(task)]
        if subtasks:
            lines = [
                f"- [{'x' if sub['completed'] else ' '}] [{sub['name']}]({sub['permalink_url']})"
                for sub in subtasks
            ]
            parts += ["## Subtasks", "\n".join(lines)]
        if comments:
            parts.append("## Comments")
            parts += [comment_markdown(c.get("created_by"), _markdown(c)) for c in comments]
        return _source(task, parts)

    async def _project(self, http: httpx.AsyncClient, gid: str) -> FetchedSource:
        project = (
            await _get(http, f"/projects/{gid}", "name,html_notes,permalink_url,workspace.gid")
        )["data"]
        self._check_workspace(project)
        tasks = await _all(http, f"/projects/{gid}/tasks", _TASK_FIELDS, limit_to=MAX_PROJECT_TASKS)
        parts = [f"# {project['name']}", _markdown(project)]
        for task in tasks:
            parts += [f"## [{task['name']}]({task['permalink_url']})", _task_text(task)]
        return _source(project, parts)


async def _get(
    http: httpx.AsyncClient, path: str, fields: str, **params: str | int
) -> Dict[str, Any]:
    response = await http.get(_API + path, params={"opt_fields": fields, **params})
    if response.status_code == 401:
        raise ValueError("Asana does not accept this token. Create a new one and update the tool.")
    if response.status_code in (403, 404):
        raise ValueError("Asana has nothing at this link, or you cannot open it.")
    if response.status_code == 429:
        raise ValueError("Asana is limiting requests. Try again in a minute.")
    response.raise_for_status()
    return response.json()


async def _all(
    http: httpx.AsyncClient,
    path: str,
    fields: str,
    limit_to: Optional[int] = None,
    **params: str,
) -> List[Dict[str, Any]]:
    """Every page of a list. Refuses a list of more than *limit_to* entries."""
    found: List[Dict[str, Any]] = []
    offset: Dict[str, str] = {}
    while True:
        page = await _get(http, path, fields, limit=_PAGE, **params, **offset)
        found += page["data"]
        following = page.get("next_page")
        if limit_to and (len(found) > limit_to or (following and len(found) == limit_to)):
            raise ValueError(
                f"This project has more than {limit_to} tasks. Import its tasks one by one."
            )
        if not following:
            return found
        offset = {"offset": following["offset"]}


def _source(item: Dict[str, Any], parts: List[str]) -> FetchedSource:
    content = "\n\n".join(part.strip() for part in parts if part.strip())
    return FetchedSource(
        id=item["gid"], title=item["name"], content=content, url=item["permalink_url"]
    )


def _markdown(item: Dict[str, Any]) -> str:
    """The item's rich text. Pictures are left out: their addresses stop working in minutes."""
    html = item.get("html_notes") or item.get("html_text") or ""
    # Outside code, Asana writes a line break as a plain newline.
    html = re.sub(
        r"<pre.*?</pre>|\n", lambda m: "<br>" if m[0] == "\n" else m[0], html, flags=re.DOTALL
    )
    return markdownify(
        html, heading_style="ATX", bullets="-", strip=["img"], table_infer_header=True
    ).strip()


def _task_text(task: Dict[str, Any]) -> str:
    """A task's fields, then its description."""
    places = [
        " / ".join(m[part]["name"] for part in ("project", "section") if m.get(part))
        for m in task.get("memberships") or []
    ]
    fields = {
        "Status": "Completed" if task["completed"] else "Open",
        "Assignee": (task.get("assignee") or {}).get("name"),
        "Due": task.get("due_on"),
        "Projects": ", ".join(places),
        "Tags": ", ".join(tag["name"] for tag in task.get("tags") or []),
    }
    fields.update((f["name"], f.get("display_value")) for f in task.get("custom_fields") or [])
    lines = "\n".join(f"- **{name}:** {value}" for name, value in fields.items() if value)
    return f"{lines}\n\n{_markdown(task)}"
