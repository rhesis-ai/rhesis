"""ClickUp for connections approved on ClickUp's own page.

Such access only works on ClickUp's MCP server. A pasted token runs the local server in
the SDK's ``clickup.json.j2`` instead. ClickUp allows as few as 100 calls a day, so an
import makes no call it can do without.
"""

import re
from typing import Any, Dict, List
from urllib.parse import urlsplit

from rhesis.backend.app.services.tool.rest.mcp_base import McpServiceClient, comment_markdown
from rhesis.backend.app.services.tool.rest.schemas import FetchedSource

#: A page with fewer comments, or replies, is the last one.
_COMMENT_PAGE = 25

# ClickUp uses both orders: /t/<workspace>/<task> and /<workspace>/t/<task>.
_LINK = re.compile(
    r"/(?:(?P<workspace>\d+)/)?(?:"
    r"t/(?:(?P<task_workspace>\d+)/)?(?P<task>[\w-]+)"
    r"|(?:docs|v/dc)/(?P<doc>[\w-]+)(?:/[\w-]+)?"
    r")/?"
)
_WRONG_LINK = "Paste the link of a ClickUp task or doc."


class ClickUpNotFound(ValueError):
    """What was asked for does not exist, or the person cannot open it."""


class ClickUpMcpClient(McpServiceClient):
    """Reads tasks and docs as the person who approved the connection.

    Only call reading tools: ClickUp lets a read-only connection change tasks.
    """

    name = "ClickUp"

    def _refusal(self, text: str) -> ValueError:
        if "RATE_LIMIT_EXCEEDED" in text:
            return ValueError(
                "You have used all the calls your ClickUp plan allows per day. Try again later."
            )
        if "not found" in text or "Access denied" in text:
            return ClickUpNotFound("ClickUp has nothing at this link, or you cannot open it.")
        return super()._refusal(text)

    async def _check(self) -> str:
        user = await self._call("clickup_get_user", {})
        return f"Connected as {user['username']}"

    async def fetch_all(self, url: str, include_children: bool = False) -> List[FetchedSource]:
        """The task or doc at *url*. A doc comes with all its pages.

        Raises:
            ValueError: If the link is not one of those, or ClickUp does not return it.
        """
        parts = urlsplit(url.strip())
        link = _LINK.fullmatch(parts.path)
        if parts.hostname != "app.clickup.com" or not link:
            raise ValueError(_WRONG_LINK)
        workspace = link["workspace"] or link["task_workspace"]
        if link["doc"] and not workspace:  # ClickUp's doc links always have one.
            raise ValueError(_WRONG_LINK)
        where = {"workspace_id": workspace} if workspace else {}
        async with self._connected():
            if link["doc"]:
                address = f"https://app.clickup.com/{workspace}/docs/{link['doc']}"
                return [await self._doc(link["doc"], where, address)]
            return [await self._task(link["task"], where)]

    async def _doc(self, doc_id: str, where: Dict[str, str], url: str) -> FetchedSource:
        listing = await self._call(
            "clickup_list_document_pages", {"document_id": doc_id, "max_page_depth": -1, **where}
        )
        page_ids = _page_ids(listing["pages"])
        if not page_ids:
            raise ValueError("This ClickUp doc has no pages.")
        answer = await self._call(
            "clickup_get_document_pages",
            {"document_id": doc_id, "page_ids": page_ids, "content_format": "text/md", **where},
        )
        pages = {page["id"]: page for page in answer["pages"]}
        if missing := set(page_ids) - pages.keys():
            raise ValueError(f"ClickUp left out {len(missing)} pages of this doc. Try again.")
        parts = []
        for page_id in page_ids:
            page = pages[page_id]
            parts += [f"# {page.get('name') or 'Untitled'}", page.get("content") or ""]
        # ClickUp names a doc after its first page.
        title = pages[page_ids[0]].get("name") or "Untitled"
        return FetchedSource(id=doc_id, title=title, content=_join(parts), url=url)

    async def _task(self, task_id: str, where: Dict[str, str]) -> FetchedSource:
        include = ["description", "subtasks", "checklists", "custom_fields"]
        task = await self._call(
            "clickup_get_task", {"task_id": task_id, "include": include, **where}
        )
        parts = [f"# {task['name']}", _fields(task), task.get("markdown_description") or ""]
        for checklist in task.get("checklists") or []:
            items = [
                f"- [{'x' if item.get('resolved') else ' '}] {item['name']}"
                for item in checklist.get("items") or []
            ]
            parts += [f"## {checklist['name']}", "\n".join(items)]
        if subtasks := task.get("subtasks"):
            lines = [f"- [{sub['name']}]({sub['url']}) ({sub['status']})" for sub in subtasks]
            parts += ["## Subtasks", "\n".join(lines)]
        parts += await self._comments(task["id"], where)
        return FetchedSource(
            id=task["id"], title=task["name"], content=_join(parts), url=task["url"]
        )

    async def _comments(self, task_id: str, where: Dict[str, str]) -> List[str]:
        comments = await self._all("clickup_get_task_comments", {"task_id": task_id, **where})
        parts = ["## Comments"] if comments else []
        for comment in comments:
            parts.append(_comment(comment))
            if comment.get("reply_count"):
                replies = await self._all(
                    "clickup_get_threaded_comments", {"comment_id": comment["id"], **where}
                )
                parts += [_comment(reply) for reply in replies]
        return parts

    async def _all(self, tool: str, arguments: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Every comment, oldest first. ClickUp returns them from the newest on."""
        found: List[Dict[str, Any]] = []
        while True:
            page = (await self._call(tool, arguments))["comments"]
            found += page
            if len(page) < _COMMENT_PAGE:
                return found[::-1]
            arguments = {**arguments, "start": page[-1]["date"], "start_id": page[-1]["id"]}


def _join(parts: List[str]) -> str:
    return "\n\n".join(part.strip() for part in parts if part.strip())


def _page_ids(pages: List[Dict[str, Any]]) -> List[str]:
    """In reading order: every page is followed by the pages below it."""
    return [i for page in pages for i in (page["id"], *_page_ids(page.get("pages") or []))]


def _comment(comment: Dict[str, Any]) -> str:
    user = comment.get("user") or {}
    return comment_markdown({"name": user.get("username")}, comment["comment_text"].strip())


def _fields(task: Dict[str, Any]) -> str:
    fields = {
        "Status": task.get("status"),
        "Priority": (task.get("priority") or {}).get("priority"),
        "Assignees": ", ".join(user["username"] for user in task.get("assignees") or []),
        "Tags": ", ".join(tag["name"] for tag in task.get("tags") or []),
    }
    fields.update((f["name"], _value(f.get("value"))) for f in task.get("custom_fields") or [])
    return "\n".join(f"- **{name}:** {value}" for name, value in fields.items() if value)


def _value(value: Any) -> str:
    """A custom field's value. Options, labels and people come as objects."""
    if isinstance(value, list):
        return ", ".join(filter(None, map(_value, value)))
    if isinstance(value, dict):
        return str(value.get("name") or value.get("label") or value.get("username") or "")
    return "" if value is None else str(value)
