"""monday.com provider manifest.

The optional ``board_id`` narrows imports to one board; it is checked to be numeric
because it is interpolated into the agent's prompt.
"""

from rhesis.backend.app.services.tool.providers._common import ApiTokenAuth, api_token_field
from rhesis.backend.app.services.tool.providers.spec import (
    FieldStore,
    OAuth2Auth,
    ProviderField,
    ProviderManifest,
    ToolAction,
    Transport,
)

_SCOPE = "me:read boards:read items:read updates:read docs:read users:read workspaces:read"


def _must_be_board_id(value: str) -> None:
    board_id = value.strip()
    # isascii: str.isdigit() alone also accepts digits such as "²" and "١٢٣".
    if not (board_id.isascii() and board_id.isdigit()):
        raise ValueError("monday.com 'board_id' must be a numeric board ID")


MANIFEST = ProviderManifest(
    key="monday",
    display_name="monday.com",
    description="Import boards, items, and docs from monday.com into your knowledge base",
    auth_methods=(
        OAuth2Auth(
            label="Connect with monday.com",
            issuer="https://auth.monday.com/mcp",
            resource="https://mcp.monday.com/mcp",
            scope=_SCOPE,
            # Not MONDAY_TOKEN: the two kinds of token work on different servers.
            credential_key="MONDAY_ACCESS_TOKEN",
        ),
        ApiTokenAuth(
            label="API token",
            help_url="https://developer.monday.com/api-reference/docs/authentication",
        ),
    ),
    fields=(
        api_token_field("MONDAY_TOKEN"),
        ProviderField(
            key="board_id",
            label="Board ID",
            store=FieldStore.METADATA,
            required=False,
            placeholder="1234567890",
            help_text="Narrows imports to one board. Leave blank for all of them.",
            validate=_must_be_board_id,
        ),
    ),
    actions={
        ToolAction.EXTRACT: Transport.MCP,
        ToolAction.TEST_CONNECTION: Transport.MCP,
    },
    mcp_template="monday.json.j2",
)
