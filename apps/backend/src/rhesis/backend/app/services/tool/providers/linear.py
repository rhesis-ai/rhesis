"""Linear provider manifest."""

from rhesis.backend.app.services.tool.providers._common import ApiTokenAuth, api_token_field
from rhesis.backend.app.services.tool.providers.spec import (
    OAuth2Auth,
    ProviderManifest,
    ToolAction,
    Transport,
)

MANIFEST = ProviderManifest(
    key="linear",
    display_name="Linear",
    description="Import issues and projects from Linear, and create issues from Rhesis tasks",
    auth_methods=(
        OAuth2Auth(
            label="Connect with Linear",
            issuer="https://mcp.linear.app",
            # The server in the SDK's linear.json.j2: tokens only work there.
            resource="https://mcp.linear.app/mcp/readonly",
            scope="read",
            write_resource="https://mcp.linear.app/mcp",
            write_scope="read write",
            credential_key="LINEAR_API_TOKEN",
        ),
        ApiTokenAuth(
            label="API key",
            help_url="https://linear.app/settings/account/security",
        ),
    ),
    fields=(api_token_field("LINEAR_API_TOKEN", label="API key"),),
    actions={
        ToolAction.CREATE_TICKET: Transport.MCP,
        ToolAction.EXTRACT: Transport.MCP,
        ToolAction.TEST_CONNECTION: Transport.MCP,
    },
    mcp_template="linear.json.j2",
)
