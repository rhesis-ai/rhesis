"""Jira provider manifest.

``JIRA_URL`` is validated against the SSRF blocklist on create as well as on
update. The old router only checked it on update, so a tool created with a URL
resolving to link-local space was accepted and only rejected on the next edit.

Every field is required for a pasted token because :class:`JiraRestClient` authenticates with HTTP
Basic ``(username, api_token)`` and has no bearer path, so token-only Jira is
not supported. A blank email would pass validation and then fail the health
check with an opaque 401.
"""

from typing import Any, Dict

from rhesis.backend.app.services.tool.providers._common import (
    ApiTokenAuth,
    api_token_field,
    base_url_field,
)
from rhesis.backend.app.services.tool.providers.spec import (
    FieldMessages,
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
    JiraMcpClient,
)
from rhesis.backend.app.services.tool.rest.jira import JiraRestClient

# Not JIRA_API_TOKEN: the two kinds of token work on different servers.
_ACCESS_TOKEN = "JIRA_ACCESS_TOKEN"
# offline_access is what lets Rhesis renew the access.
_SCOPE = (
    "offline_access read:jira:agent-interface search:jira:agent-interface "
    "write:jira:agent-interface"
)


def _client(
    credentials: Dict[str, str], _metadata: Dict[str, Any]
) -> JiraMcpClient | JiraRestClient:
    if access_token := credentials.get(_ACCESS_TOKEN):
        return JiraMcpClient.from_token(access_token)
    return JiraRestClient(
        base_url=credentials.get("JIRA_URL", ""),
        username=credentials.get("JIRA_USERNAME", ""),
        api_token=credentials.get("JIRA_API_TOKEN", ""),
    )


MANIFEST = ProviderManifest(
    key="jira",
    display_name="Jira",
    description="Create Jira issues directly from Rhesis tasks",
    auth_methods=(
        OAuth2Auth(
            label="Connect with Jira",
            issuer=ATLASSIAN_ISSUER,
            resource=ATLASSIAN_MCP_URL,
            scope=_SCOPE,
            # Creating issues is all Rhesis does in Jira, so it asks for that right away.
            write_resource=ATLASSIAN_MCP_URL,
            write_scope=_SCOPE,
            credential_key=_ACCESS_TOKEN,
        ),
        ApiTokenAuth(
            label="API token",
            help_url="https://id.atlassian.com/manage-profile/security",
        ),
    ),
    fields=(
        base_url_field("JIRA_URL", "Workspace URL", required=True),
        ProviderField(
            key="JIRA_USERNAME",
            label="Atlassian email",
            store=FieldStore.CREDENTIALS,
            preserve_on_update=True,
            help_text="The account the API token belongs to.",
        ),
        api_token_field("JIRA_API_TOKEN"),
        ProviderField(
            key="space_key",
            label="Project key",
            store=FieldStore.METADATA,
            messages=FieldMessages(
                missing="Jira integrations require 'space_key'",
                invalid="Jira 'space_key' must be non-empty",
                container_missing="Jira integrations require 'space_key'",
            ),
        ),
    ),
    actions={
        ToolAction.TEST_CONNECTION: Transport.REST,
        ToolAction.CREATE_TICKET: Transport.REST,
    },
    rest_client=_client,
    mcp_template="jira.json.j2",
)
