"""GitLab provider manifest."""

from typing import Any, Dict

from rhesis.backend.app.services.tool.exceptions import ToolConfigurationError
from rhesis.backend.app.services.tool.providers._common import (
    ApiTokenAuth,
    api_token_field,
    base_url_field,
    must_be_namespace,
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
from rhesis.backend.app.services.tool.rest.gitlab_mcp import (
    GITLAB_ISSUER,
    GITLAB_MCP_URL,
    GitLabMcpClient,
)

# Not the pasted token's key: the two kinds of token work on different servers.
_ACCESS_TOKEN = "GITLAB_ACCESS_TOKEN"


def _client(credentials: Dict[str, str], _metadata: Dict[str, Any]) -> GitLabMcpClient:
    if access_token := credentials.get(_ACCESS_TOKEN):
        return GitLabMcpClient.from_token(access_token)
    raise ToolConfigurationError(
        "Creating issues needs a GitLab connection approved on GitLab.com, not a token."
    )


MANIFEST = ProviderManifest(
    key="gitlab",
    display_name="GitLab",
    description=(
        "Import issues, merge requests, and wiki pages from GitLab projects, "
        "and create issues from Rhesis tasks"
    ),
    auth_methods=(
        OAuth2Auth(
            label="Connect with GitLab.com",
            issuer=GITLAB_ISSUER,
            resource=GITLAB_MCP_URL,
            # GitLab's only scope for its MCP server. It covers writing too.
            scope="mcp",
            write_resource=GITLAB_MCP_URL,
            write_scope="mcp",
            credential_key=_ACCESS_TOKEN,
            # GitLab allows a few registrations per hour from one address.
            shares_registration=True,
        ),
        ApiTokenAuth(
            label="Personal access token",
            help_url="https://docs.gitlab.com/user/profile/personal_access_tokens/",
            creates_issues=False,
        ),
    ),
    fields=(
        api_token_field("GITLAB_PERSONAL_ACCESS_TOKEN", label="Personal access token"),
        base_url_field(
            "GITLAB_API_URL",
            "GitLab API URL",
            help_text="Self-managed instances only. Leave blank for gitlab.com.",
            require_https=False,
        ),
        ProviderField(
            key="project.namespace",
            label="Project",
            store=FieldStore.METADATA,
            placeholder="my-group/my-project",
            validate=must_be_namespace,
            messages=FieldMessages(
                missing="GitLab project must include 'namespace'",
                invalid="GitLab 'namespace' must be a non-empty group/project path",
                container_missing="GitLab integrations require project metadata",
            ),
        ),
    ),
    actions={
        ToolAction.CREATE_TICKET: Transport.REST,
        ToolAction.EXTRACT: Transport.MCP,
        ToolAction.TEST_CONNECTION: Transport.MCP,
    },
    rest_client=_client,
    mcp_template="gitlab.json.j2",
)
