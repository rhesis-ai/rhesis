"""Jira REST API client for deterministic issue creation."""

import logging
from typing import Any, Dict, List

from rhesis.backend.app.services.tool.rest.schemas import TASK_LINK_TEXT, IssueDestination
from rhesis.backend.app.services.tool.url_validation import validate_base_url
from rhesis.backend.app.utils.ssrf_http_client import guarded_async_client

logger = logging.getLogger(__name__)


class JiraRestClient:
    """Creates Jira issues directly via the Jira REST API v3.

    Uses HTTP Basic Auth (username + API token) against the customer's
    Atlassian cloud instance.
    """

    destination_label = "Project"

    def __init__(self, base_url: str, username: str, api_token: str):
        validate_base_url(base_url, "JIRA_URL")
        self._base_url = base_url.rstrip("/")
        self._auth = (username, api_token)

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Verify credentials and return available projects.

        Calls /rest/api/3/myself for auth and /rest/api/3/project for the
        project list, returned as ``additional_metadata.spaces`` so the
        frontend space selector is populated.
        """
        async with guarded_async_client(timeout=30.0) as client:
            me_resp = await client.get(f"{self._base_url}/rest/api/3/myself", auth=self._auth)
            if me_resp.status_code != 200:
                return {
                    "is_authenticated": "No",
                    "message": f"Authentication failed: {me_resp.status_code}",
                }

            display = me_resp.json().get("displayName", "")

            projects_resp = await client.get(
                f"{self._base_url}/rest/api/3/project",
                auth=self._auth,
                params={"maxResults": 100},
            )

            space_key = (tool_metadata or {}).get("space_key")
            if isinstance(space_key, str) and space_key.strip():
                key = space_key.strip()
                project_resp = await client.get(
                    f"{self._base_url}/rest/api/3/project/{key}",
                    auth=self._auth,
                )
                if project_resp.status_code != 200:
                    return {
                        "is_authenticated": "No",
                        "message": f"Jira project '{key}' not found or not accessible.",
                    }

        spaces: List[Dict[str, str]] = []
        if projects_resp.status_code == 200:
            spaces = [{"key": p["key"], "name": p["name"]} for p in projects_resp.json()]

        result: Dict[str, Any] = {
            "is_authenticated": "Yes",
            "message": f"Connected as {display}",
        }
        if spaces:
            result["additional_metadata"] = {"spaces": spaces}
        return result

    def configured_destination(self, tool_metadata: Dict[str, Any]) -> IssueDestination:
        space_key = tool_metadata.get("space_key")
        if not space_key:
            raise ValueError("Jira tool is not configured with a space_key")
        return IssueDestination(id=space_key, name=space_key)

    async def create_issue(
        self,
        project_key: str,
        summary: str,
        description: str = "",
        link: str = "",
        issue_type: str = "Task",
    ) -> Dict[str, Any]:
        """Create a Jira issue and return its key and URL.

        Args:
            project_key: Jira project key (e.g. "PROJ").
            summary: Issue summary / title.
            description: Optional plain-text description.
            link: Where the task is in Rhesis.
            issue_type: Issue type name, defaults to "Task".

        Returns:
            Dict with ``issue_key`` and ``issue_url``.

        Raises:
            ValueError: On authentication failure or API error.
        """
        url = f"{self._base_url}/rest/api/3/issue"
        content = [{"type": "text", "text": description or summary}]
        paragraphs = [{"type": "paragraph", "content": content}]
        if link:
            mark = {"type": "link", "attrs": {"href": link}}
            content = [{"type": "text", "text": TASK_LINK_TEXT, "marks": [mark]}]
            paragraphs.append({"type": "paragraph", "content": content})
        payload = {
            "fields": {
                "project": {"key": project_key},
                "summary": summary,
                "description": {
                    "type": "doc",
                    "version": 1,
                    "content": paragraphs,
                },
                "issuetype": {"name": issue_type},
            }
        }

        async with guarded_async_client(timeout=30.0) as client:
            resp = await client.post(url, json=payload, auth=self._auth)

        if resp.status_code == 401:
            raise ValueError("Jira authentication failed. Check your username and API token.")
        if resp.status_code == 403:
            raise ValueError(
                f"Permission denied creating issue in project '{project_key}'. "
                "Ensure the user has the 'Create Issues' permission."
            )
        if resp.status_code == 404:
            raise ValueError(f"Jira project '{project_key}' not found or not accessible.")

        if not resp.is_success:
            error_detail = resp.text[:300]
            raise ValueError(f"Jira API error {resp.status_code}: {error_detail}")

        data = resp.json()
        issue_key = data["key"]
        issue_url = f"{self._base_url}/browse/{issue_key}"
        return {"issue_key": issue_key, "issue_url": issue_url}
