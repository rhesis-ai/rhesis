"""monday.com provider manifest.

Token-only, like Shortcut. The optional ``board_id`` narrows the agent to one
board; it is checked to be numeric because it is interpolated into the agent's
prompt.
"""

from rhesis.backend.app.services.tool.providers._common import ApiTokenAuth, api_token_field
from rhesis.backend.app.services.tool.providers.spec import (
    FieldStore,
    ProviderField,
    ProviderManifest,
    ToolAction,
    Transport,
)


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
