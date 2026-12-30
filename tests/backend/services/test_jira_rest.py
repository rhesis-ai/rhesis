"""Tests for JiraRestClient."""

from unittest.mock import AsyncMock, Mock, patch

import pytest

from rhesis.backend.app.services.tool.rest.jira import JiraRestClient


@pytest.mark.unit
@pytest.mark.asyncio
class TestJiraRestClient:
    """Test JiraRestClient.create_issue error handling."""

    async def test_create_issue_401_raises(self):
        """401 from Jira maps to a clear ValueError."""
        from unittest.mock import patch as _patch

        import httpx

        client = JiraRestClient(
            base_url="https://test.atlassian.net",
            username="user@test.com",
            api_token="token",
        )

        mock_resp = Mock(spec=httpx.Response)
        mock_resp.status_code = 401
        mock_resp.is_success = False
        mock_resp.text = "Unauthorized"

        with _patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp):
            with pytest.raises(ValueError, match="authentication failed"):
                await client.create_issue("PROJ", "summary")

    async def test_create_issue_404_raises(self):
        """404 from Jira maps to a clear ValueError about the project."""
        from unittest.mock import patch as _patch

        import httpx

        client = JiraRestClient(
            base_url="https://test.atlassian.net",
            username="user@test.com",
            api_token="token",
        )

        mock_resp = Mock(spec=httpx.Response)
        mock_resp.status_code = 404
        mock_resp.is_success = False
        mock_resp.text = "Not Found"

        with _patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp):
            with pytest.raises(ValueError, match="not found"):
                await client.create_issue("BADKEY", "summary")

    async def test_create_issue_links_back_to_the_task(self):
        client = JiraRestClient("https://test.atlassian.net", "user@test.com", "token")
        created = Mock(status_code=201, is_success=True, json=lambda: {"key": "PROJ-1"})
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=created) as post:
            issue = await client.create_issue("PROJ", "Title", "Text", "https://r/t")
        assert issue["issue_url"] == "https://test.atlassian.net/browse/PROJ-1"
        text, link = post.await_args.kwargs["json"]["fields"]["description"]["content"]
        assert text["content"] == [{"type": "text", "text": "Text"}]
        assert link["content"][0]["marks"] == [{"type": "link", "attrs": {"href": "https://r/t"}}]
