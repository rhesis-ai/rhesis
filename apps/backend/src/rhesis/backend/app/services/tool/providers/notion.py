"""Notion provider manifest."""

from typing import Dict

from rhesis.backend.app.services.tool.providers._common import ApiTokenAuth, api_token_field
from rhesis.backend.app.services.tool.providers.spec import (
    OAuth2Auth,
    ProviderManifest,
    ToolAction,
    Transport,
)
from rhesis.backend.app.services.tool.rest.notion import NotionRestClient
from rhesis.backend.app.services.tool.rest.notion_mcp import NotionMcpClient

_ACCESS_TOKEN = "NOTION_ACCESS_TOKEN"


def _client(credentials: Dict[str, str]) -> NotionMcpClient | NotionRestClient:
    if access_token := credentials.get(_ACCESS_TOKEN):
        return NotionMcpClient(access_token)
    return NotionRestClient(token=credentials.get("NOTION_TOKEN", ""))


MANIFEST = ProviderManifest(
    key="notion",
    display_name="Notion",
    description="Pull pages and databases into your knowledge base as test context",
    auth_methods=(
        OAuth2Auth(
            label="Connect with Notion",
            issuer="https://mcp.notion.com",
            # The server in the SDK's notion.json.j2.
            resource="https://mcp.notion.com/mcp",
            scope="default",
            # Not NOTION_TOKEN: the two kinds of token work on different servers.
            credential_key=_ACCESS_TOKEN,
        ),
        ApiTokenAuth(
            label="Internal integration token",
            help_url="https://www.notion.so/profile/integrations/internal/",
        ),
    ),
    fields=(api_token_field("NOTION_TOKEN", label="Integration token"),),
    actions={
        ToolAction.EXTRACT: Transport.REST,
        ToolAction.TEST_CONNECTION: Transport.REST,
    },
    rest_client=_client,
    mcp_template="notion.json.j2",
)
