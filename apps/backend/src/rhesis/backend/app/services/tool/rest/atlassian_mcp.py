"""Jira and Confluence for connections approved on Atlassian's own page.

Such access only works on Atlassian's MCP server, while a pasted API token only works
on the REST APIs. The calls are fixed, so no model is involved.
"""

import json
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, NamedTuple, Optional
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp.shared.exceptions import McpError

from rhesis.backend.app.services.tool.rest.schemas import (
    TASK_LINK_TEXT,
    FetchedSource,
    IssueDestination,
    SkippedItem,
)
from rhesis.sdk.agents.mcp import MCPClient

logger = logging.getLogger(__name__)

#: The authorization server of ``ATLASSIAN_MCP_URL``.
ATLASSIAN_ISSUER = "https://auth.atlassian.com/VCeDsk8ZHncYF1g234fKtc4lNipbBhu3"
ATLASSIAN_MCP_URL = "https://mcp.atlassian.com/v2/mcp"

_SITES_URL = "https://api.atlassian.com/oauth/token/accessible-resources"

_TIMEOUT_SECONDS = 30.0
_PAGE_SIZE = 100
#: The most levels below a page that Confluence lists in one request.
_MAX_DEPTH = 10
_PAGE_TYPES = ("page", "blogpost")


class AtlassianRefusal(ValueError):
    """Atlassian answered with an error. *status* is its HTTP status, if it gave one."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


# Atlassian takes either of these as the cloudId of a call.
class _Site(NamedTuple):
    id: str
    host: str


class _AtlassianClient:
    name: str
    #: The read operation that shows whether the product is there.
    probe: str

    def __init__(self, client: MCPClient):
        self._client = client

    @classmethod
    def from_token(cls, access_token: str) -> "_AtlassianClient":
        headers = {"Authorization": f"Bearer {access_token}"}
        params = {"url": ATLASSIAN_MCP_URL, "headers": headers}
        return cls(MCPClient("atlassian", "http", params))

    @asynccontextmanager
    async def _connected(self) -> AsyncIterator[None]:
        try:
            await self._client.connect()
            yield
        except ConnectionError as e:
            logger.warning("Could not connect to Atlassian: %s", e)
            raise ValueError(
                f"{self.name} no longer accepts this connection. Reconnect it on the Tools page. "
                "If that does not help, ask your Atlassian admin whether Rhesis is allowed."
                if str(e).startswith(("401", "403"))
                else f"Could not reach {self.name}. Try again."
            ) from e
        finally:
            await self._client.disconnect()

    async def _call(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            result = await self._client.call_tool(tool, arguments)
        except McpError as e:
            raise AtlassianRefusal(f"{self.name} refused the request. {e}") from e
        text = "".join(getattr(block, "text", "") for block in result.content)
        try:
            answer = json.loads(text)
        except json.JSONDecodeError:
            answer = {"message": text[:300]}
        data = answer.get("data")
        if not result.isError and isinstance(data, dict):
            # A refused change comes back as a success with the error inside.
            if not data.get("error"):
                return data
            answer = {**data, "statusCode": data.get("status")}
        reasons = [p["reason"] for p in answer.get("problems") or [] if p.get("reason")]
        message = " ".join(reasons) or str(answer.get("message", ""))
        logger.warning("%s refused %s: %s", self.name, tool, message[:300])
        raise AtlassianRefusal(
            f"{self.name} refused the request. {message[:300]}", answer.get("statusCode")
        )

    async def _read(self, name: str, site: str, inputs: Dict[str, Any]) -> Dict[str, Any]:
        """Call one of the read operations the server does not list as a tool of its own."""
        return await self._call("executeRead", {"name": name, "cloudId": site, "inputs": inputs})

    async def _sites(self) -> List[_Site]:
        """The sites the person approved.

        The server has a tool for this too, but it needs access to the person's profile.
        """
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as http:
            answer = await http.get(_SITES_URL, headers=self._client.transport_params["headers"])
        if answer.status_code in (401, 403):
            raise ConnectionError(f"{answer.status_code} {answer.reason_phrase}")
        answer.raise_for_status()
        return [
            _Site(site["id"], urlsplit(site["url"]).hostname or site["url"])
            for site in answer.json()
        ]

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Verify the connection by reading something from each approved site."""
        try:
            async with self._connected():
                sites = await self._sites()
                for site in sites:
                    await self._read(self.probe, site.id, {})
        except AtlassianRefusal as e:
            if e.status != 404:
                return {"is_authenticated": "No", "message": str(e)}
            sites = []
        except ValueError as e:
            return {"is_authenticated": "No", "message": str(e)}
        if not sites:
            return {
                "is_authenticated": "No",
                "message": f"The Atlassian site you approved does not have {self.name}.",
            }
        hosts = ", ".join(site.host for site in sites)
        return {"is_authenticated": "Yes", "message": f"Connected to {hosts}"}


class JiraMcpClient(_AtlassianClient):
    """Creates Jira issues as the person who approved the connection."""

    name = "Jira"
    probe = "listJiraProjects"
    destination_label = "Project"

    def configured_destination(self, tool_metadata: Dict[str, Any]) -> Optional[IssueDestination]:
        return None

    async def list_destinations(self) -> List[IssueDestination]:
        async with self._connected():
            sites = await self._sites()
            found: List[IssueDestination] = []
            for site in sites:
                suffix = f", {site.host}" if len(sites) > 1 else ""
                for project in await self._projects(site):
                    name = f"{project['name']} ({project['key']}{suffix})"
                    found.append(IssueDestination(id=f"{site.id}/{project['key']}", name=name))
        return found

    async def _projects(self, site: _Site) -> List[Dict[str, Any]]:
        projects: List[Dict[str, Any]] = []
        while True:
            inputs = {"action": "create", "startAt": len(projects), "maxResults": _PAGE_SIZE}
            answer = await self._read("listJiraProjects", site.id, inputs)
            projects += answer["values"]
            if answer.get("isLast", True) or not answer["values"]:
                return projects

    async def _issue_type(self, site_id: str, project_key: str) -> str:
        """Task where the project has it. Projects can rename or remove it."""
        try:
            answer = await self._read(
                "listJiraProjectIssueTypesMetadata", site_id, {"projectIdOrKey": project_key}
            )
        except AtlassianRefusal as e:
            if e.status != 404:
                raise
            raise ValueError(
                f"Jira has no project {project_key}, or you cannot create issues in it."
            ) from e
        names = [kind["name"] for kind in answer["issueTypes"] if not kind["subtask"]]
        if not names or "Task" in names:
            return "Task"
        return next((name for name in names if name != "Epic"), names[0])

    async def create_issue(
        self, destination: str, title: str, description: str, link: str
    ) -> Dict[str, Any]:
        """Create an issue and return its ``issue_key`` and ``issue_url``."""
        site_id, _, project_key = destination.partition("/")
        async with self._connected():
            # Read first: once the issue exists, nothing may fail before the task has it.
            host = next((site.host for site in await self._sites() if site.id == site_id), None)
            if not host or not project_key:
                raise ValueError("Choose a project from the list.")
            issue = {
                "cloudId": site_id,
                "projectKey": project_key,
                "summary": title,
                "issueType": await self._issue_type(site_id, project_key),
                "description": f"{description}\n\n[{TASK_LINK_TEXT}]({link})".strip(),
            }
            try:
                created = await self._call("createJiraIssue", issue)
            except ConnectionError as e:
                raise ValueError(
                    "Jira did not confirm the issue. Check there that it was not created, "
                    "then try again."
                ) from e
        key = created["key"]
        return {"issue_key": key, "issue_url": f"https://{host}/browse/{key}"}


class ConfluenceMcpClient(_AtlassianClient):
    """Reads Confluence pages as the person who approved the connection."""

    name = "Confluence"
    probe = "listConfluenceSpaces"

    async def fetch_all(self, url: str, include_children: bool = False) -> List[FetchedSource]:
        """The page at *url*, followed by the pages below it if asked for.

        Raises:
            ValueError: If the link is not a page, or Confluence does not return it.
        """
        parts = urlsplit(url.strip())
        if not parts.hostname or not parts.path.startswith("/wiki/"):
            raise ValueError("Paste the link of a Confluence page.")
        host = parts.hostname
        async with self._connected():
            if host not in [site.host for site in await self._sites()]:
                raise ValueError(
                    f"This connection has no access to Confluence on {host}. "
                    "Reconnect it on the Tools page and choose that site."
                )
            page = await self._page(host, await self._which(host, parts.path, parts.query))
            sources = [page]
            if include_children:
                for item in await self._below(host, page.id):
                    try:
                        if item["type"] not in _PAGE_TYPES:
                            raise ValueError("Only pages are imported.")
                        sources.append(await self._page(host, {"contentId": item["id"]}))
                    except ValueError as e:
                        page.skipped.append(
                            SkippedItem(item["title"], str(e), _page_url(host, item["id"]))
                        )
        return sources

    async def _which(self, host: str, path: str, query: str) -> Dict[str, str]:
        """What to ask for. A space's own link stands for its home page."""
        if page_id := parse_qs(query).get("pageId"):  # The form sources are saved with.
            return {"contentId": page_id[0]}
        segments = path.strip("/").split("/")  # wiki/spaces/KEY/overview
        if len(segments) > 2 and segments[1] == "spaces" and segments[3:] in ([], ["overview"]):
            if home := parse_qs(query).get("homepageId"):
                return {"contentId": home[0]}
            answer = await self._read("listConfluenceSpaces", host, {"keys": segments[2]})
            if not answer["results"]:
                raise ValueError("Confluence has no space at this link, or you cannot open it.")
            return {"contentId": answer["results"][0]["homepageId"]}
        return {"contentUrl": f"https://{host}{path}"}

    async def _page(self, host: str, which: Dict[str, str]) -> FetchedSource:
        arguments = {"cloudId": host, "detail": "full", "content_format": "markdown", **which}
        try:
            page = await self._call("getConfluenceContent", arguments)
        except AtlassianRefusal as e:
            if e.status == 404:
                raise ValueError(
                    "Confluence has no published page at this link, or you cannot open it."
                ) from e
            if e.status == 400:
                raise ValueError("Paste the link of a Confluence page.") from e
            raise ValueError("Confluence could not return this page. Try again.") from e
        if page["type"] not in _PAGE_TYPES:
            raise ValueError("Paste the link of a Confluence page.")
        return FetchedSource(
            id=page["id"],
            title=page["title"] or "Untitled",
            content=(page.get("body") or {}).get("value") or "",
            url=_page_url(host, page["id"]),
        )

    async def _below(self, host: str, page_id: str) -> List[Dict[str, Any]]:
        """Everything published below a page, at any depth. Folders only hold other items."""
        found: List[Dict[str, Any]] = []
        parents = [page_id]
        while parents:
            inputs = {"contentId": parents.pop(), "depth": _MAX_DEPTH, "limit": _PAGE_SIZE}
            while True:
                answer = await self._read("getConfluenceContentDescendants", host, inputs)
                found += answer["results"]
                parents += [i["id"] for i in answer["results"] if i["depth"] == _MAX_DEPTH]
                next_page = parse_qs(urlsplit(answer["_links"].get("next", "")).query)
                if "cursor" not in next_page:
                    break
                inputs = {**inputs, "cursor": next_page["cursor"][0]}
        return [i for i in found if i["type"] != "folder" and i["status"] == "current"]


def _page_url(host: str, page_id: str) -> str:
    return f"https://{host}/wiki/pages/viewpage.action?pageId={page_id}"
