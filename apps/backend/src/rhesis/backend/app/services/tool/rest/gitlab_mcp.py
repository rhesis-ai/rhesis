"""GitLab.com for connections approved on GitLab's own page.

Such access only works on GitLab's MCP server. A pasted token, also for self-managed
GitLab, runs the local server in the SDK's ``gitlab.json.j2`` instead.
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlsplit

from mcp.shared.exceptions import McpError

from rhesis.backend.app.services.tool.rest.mcp_base import McpServiceClient
from rhesis.backend.app.services.tool.rest.schemas import (
    TASK_LINK_TEXT,
    FetchedSource,
    IssueDestination,
)
from rhesis.sdk.agents.mcp import MCPClient

logger = logging.getLogger(__name__)

GITLAB_ISSUER = "https://gitlab.com"
GITLAB_MCP_URL = "https://gitlab.com/api/v4/mcp"

_PAGE_SIZE = 100
_WIKI_LINES = 2000
_LINK = re.compile(
    r"/(?P<path>.+?)/-/(?:"
    r"(?P<kind>issues|work_items|epics|merge_requests)/\d+(?=/|$)"
    r"|wikis(?:/(?P<slug>.+))?$)"
)
_WRONG_LINK = "Paste the link of a GitLab.com issue, merge request or wiki page."
#: GitLab refuses a text with a line like this, even in a code block.
_SLASH_LINE = re.compile(r"^(\s*)/", re.MULTILINE)
_ERROR_PREFIX = re.compile(r"^(Tool execution failed|Validation error): ")


class GitLabNotFound(ValueError):
    """What was asked for does not exist, or the person cannot open it."""


class GitLabMcpClient(McpServiceClient):
    """Reads GitLab items and creates issues as the person who approved the connection."""

    name = "GitLab"
    destination_label = "Project"

    @classmethod
    def from_token(cls, access_token: str) -> "GitLabMcpClient":
        """A client that may write. Imports use the read-only one from the SDK's template."""
        headers = {"Authorization": f"Bearer {access_token}"}
        return cls(MCPClient("gitlab", "http", {"url": GITLAB_MCP_URL, "headers": headers}))

    async def _call(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            result = await self._client.call_tool(tool, arguments)
        except McpError as e:
            raise ValueError(f"GitLab refused the request. {e}") from e
        text = "".join(getattr(block, "text", "") for block in result.content)
        if not result.isError:
            return json.loads(text)
        message = _ERROR_PREFIX.sub("", text)[:300]
        logger.warning("GitLab refused %s: %s", tool, message)
        error = GitLabNotFound if "not found" in message else ValueError
        raise error(f"GitLab refused the request. {message}")

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Verify the connection by listing a project."""
        try:
            async with self._connected():
                await self._call("list_projects", {"min_access_level": "guest", "first": 1})
        except ValueError as e:
            return {"is_authenticated": "No", "message": str(e)}
        return {"is_authenticated": "Yes", "message": "Connected to GitLab.com"}

    # --- importing ----------------------------------------------------------

    async def fetch_all(self, url: str, include_children: bool = False) -> List[FetchedSource]:
        """The issue, epic, merge request or wiki page at *url*. None of them has children.

        Raises:
            ValueError: If the link is not one of those, or GitLab does not return it.
        """
        parts = urlsplit(url.strip())
        link = _LINK.match(parts.path)
        if parts.hostname != "gitlab.com" or not link:
            raise ValueError(_WRONG_LINK)
        async with self._connected():
            try:
                if not link["kind"]:
                    return [await self._wiki_page(link["path"], link["slug"] or "home")]
                item = f"https://gitlab.com{link[0]}"
                if link["kind"] == "merge_requests":
                    return [await self._item("get_merge_request", item)]
                return [await self._item("get_work_item", item)]
            except GitLabNotFound as e:
                raise ValueError("GitLab has nothing at this link, or you cannot open it.") from e

    async def _item(self, tool: str, url: str) -> FetchedSource:
        arguments: Dict[str, Any] = {"url": url, "include": ["notes"], "notes_first": _PAGE_SIZE}
        comments: List[str] = []
        while True:
            item = await self._call(tool, arguments)
            notes = item["notes"] if "notes" in item else item["features"]["notes"]["notes"]
            comments += [_comment(note) for note in notes["nodes"] if _is_public_comment(note)]
            if not notes["pageInfo"]["hasNextPage"]:
                break
            arguments["notes_after"] = notes["pageInfo"]["endCursor"]
        text = [f"# {item['title']}", (item.get("description") or "").strip()]
        if comments:
            text += ["## Comments", *comments]
        return FetchedSource(
            id=str(item["id"]),
            title=item["title"],
            content="\n\n".join(part for part in text if part),
            url=item["webUrl"],
        )

    async def _wiki_page(self, path: str, slug: str) -> FetchedSource:
        group = path.startswith("groups/")
        arguments: Dict[str, Any] = {
            "group_id" if group else "project_id": path.removeprefix("groups/"),
            "slug": unquote(slug),
            "limit": _WIKI_LINES,
        }
        content = ""
        position = (0, 0)
        while True:
            page = await self._call("get_wiki_page", arguments)
            content += page["content"]
            following = _continue_at(page.get("system_instruction") or "")
            # Not "truncated": that stays true on the last part of a long page.
            lines = page["metadata"]
            if not following and lines["returned_lines"]["end"] >= lines["total_lines"]:
                break
            if not following or following <= position:
                raise ValueError("GitLab did not return the whole page. Try again.")
            position = following
            arguments["offset"], arguments["line_byte_offset"] = position
        return FetchedSource(
            id=page["slug"], title=page["title"], content=content, url=page["webUrl"]
        )

    # --- creating issues ----------------------------------------------------

    def configured_destination(self, tool_metadata: Dict[str, Any]) -> Optional[IssueDestination]:
        namespace = (tool_metadata.get("project") or {}).get("namespace")
        return IssueDestination(id=namespace, name=namespace) if namespace else None

    async def list_destinations(self) -> List[IssueDestination]:
        """The projects the person is a member of. Guests can create issues too."""
        arguments: Dict[str, Any] = {
            "min_access_level": "guest",
            "archived": "exclude",
            "first": _PAGE_SIZE,
        }
        found: List[IssueDestination] = []
        async with self._connected():
            while True:
                answer = await self._call("list_projects", arguments)
                found += [
                    IssueDestination(id=project["fullPath"], name=project["fullPath"])
                    for project in answer["nodes"]
                ]
                if not answer["pageInfo"]["hasNextPage"]:
                    return found
                arguments["after"] = answer["pageInfo"]["endCursor"]

    async def create_issue(
        self, project: str, title: str, description: str, link: str
    ) -> Dict[str, Any]:
        """Create an issue and return its ``issue_key`` and ``issue_url``."""
        text = _SLASH_LINE.sub(r"\1\\/", description)
        issue = {
            "project_id": project,
            "type_name": "Issue",
            "title": title,
            "description": f"{text}\n\n[{TASK_LINK_TEXT}]({link})".strip(),
        }
        async with self._connected():
            try:
                created = await self._create("save_work_item", issue)
            except GitLabNotFound as e:
                raise ValueError(
                    f"GitLab has no project {project}, or you cannot create issues in it."
                ) from e
        return {"issue_key": f"#{created['iid']}", "issue_url": created["web_url"]}


def _is_public_comment(note: Dict[str, Any]) -> bool:
    """Not GitLab's own log lines, and not comments meant for project members only."""
    return not note["system"] and not note["internal"]


def _comment(note: Dict[str, Any]) -> str:
    author = (note.get("author") or {}).get("name") or "Unknown"
    return f"**{author}:** {note['body']}"


def _continue_at(instruction: str) -> Optional[Tuple[int, int]]:
    """Line and byte to go on from. GitLab only gives them inside a sentence."""
    found = re.search(r"\{.*?\}", instruction)
    if not found:
        return None
    following = json.loads(found[0])
    return following.get("offset", 0), following.get("line_byte_offset", 0)
