"""Asana provider manifest."""

from typing import Any, Dict

from rhesis.backend.app.services.tool.providers._common import ApiTokenAuth, api_token_field
from rhesis.backend.app.services.tool.providers.spec import (
    FieldStore,
    ProviderField,
    ProviderManifest,
    ToolAction,
    Transport,
)
from rhesis.backend.app.services.tool.rest.asana import AsanaRestClient

_TOKEN = "ASANA_ACCESS_TOKEN"
_TOKEN_PAGE = "https://app.asana.com/0/my-apps"


def _client(credentials: Dict[str, str], metadata: Dict[str, Any]) -> AsanaRestClient:
    return AsanaRestClient(
        token=credentials.get(_TOKEN, ""),
        workspace_gid=(metadata.get("workspace_gid") or "").strip() or None,
    )


MANIFEST = ProviderManifest(
    key="asana",
    display_name="Asana",
    description="Import tasks and projects from Asana into your knowledge base",
    auth_methods=(
        ApiTokenAuth(
            label="Personal access token",
            help_url=_TOKEN_PAGE,
        ),
    ),
    fields=(
        api_token_field(
            _TOKEN,
            label="Personal access token",
            help_text="Rhesis reads what you can open in Asana.",
            help_url=_TOKEN_PAGE,
        ),
        ProviderField(
            key="workspace_gid",
            label="Workspace ID",
            store=FieldStore.METADATA,
            required=False,
            help_text="Narrows imports to one workspace. Leave blank for all of them.",
        ),
    ),
    actions={
        ToolAction.EXTRACT: Transport.REST,
        ToolAction.TEST_CONNECTION: Transport.REST,
    },
    rest_client=_client,
)
