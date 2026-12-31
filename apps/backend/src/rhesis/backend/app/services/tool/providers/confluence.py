"""Confluence provider manifest."""

from typing import Any, Dict

from rhesis.backend.app.services.tool.providers._common import (
    ApiTokenAuth,
    api_token_field,
    base_url_field,
)
from rhesis.backend.app.services.tool.providers.spec import (
    FieldStore,
    OAuth2Auth,
    ProviderField,
    ProviderManifest,
    ToolAction,
    Transport,
)
from rhesis.backend.app.services.tool.rest.atlassian_mcp import (
    ATLASSIAN_ISSUER,
    ATLASSIAN_MCP_URL,
    ConfluenceMcpClient,
)
from rhesis.backend.app.services.tool.rest.confluence import ConfluenceRestClient

# Not CONFLUENCE_API_TOKEN: the two kinds of token work on different servers.
_ACCESS_TOKEN = "CONFLUENCE_ACCESS_TOKEN"
# offline_access is what lets Rhesis renew the access.
_SCOPE = "offline_access read:confluence:agent-interface search:confluence:agent-interface"


def _client(
    credentials: Dict[str, str], _metadata: Dict[str, Any]
) -> ConfluenceMcpClient | ConfluenceRestClient:
    if access_token := credentials.get(_ACCESS_TOKEN):
        return ConfluenceMcpClient.from_token(access_token)
    return ConfluenceRestClient(
        base_url=credentials.get("CONFLUENCE_URL", ""),
        username=credentials.get("CONFLUENCE_USERNAME", ""),
        api_token=credentials.get("CONFLUENCE_API_TOKEN", ""),
    )


MANIFEST = ProviderManifest(
    key="confluence",
    display_name="Confluence",
    description="Import Confluence pages into your knowledge base",
    auth_methods=(
        OAuth2Auth(
            label="Connect with Confluence",
            issuer=ATLASSIAN_ISSUER,
            resource=ATLASSIAN_MCP_URL,
            scope=_SCOPE,
            credential_key=_ACCESS_TOKEN,
        ),
        ApiTokenAuth(
            label="API token",
            help_url="https://id.atlassian.com/manage-profile/security",
        ),
    ),
    fields=(
        base_url_field("CONFLUENCE_URL", "Workspace URL", required=True),
        ProviderField(
            key="CONFLUENCE_USERNAME",
            label="Atlassian email",
            store=FieldStore.CREDENTIALS,
            preserve_on_update=True,
            help_text="The account the API token belongs to.",
        ),
        api_token_field("CONFLUENCE_API_TOKEN"),
        ProviderField(
            key="space_key",
            label="Space",
            store=FieldStore.METADATA,
            required=False,
            help_text="Optional. A space key such as ENG; searches stay in that space.",
        ),
    ),
    actions={
        ToolAction.EXTRACT: Transport.MCP,
        ToolAction.TEST_CONNECTION: Transport.REST,
    },
    rest_client=_client,
    mcp_template="confluence.json.j2",
)
