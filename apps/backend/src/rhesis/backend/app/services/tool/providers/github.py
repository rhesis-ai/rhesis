"""GitHub provider manifest.

``repository.owner`` and ``repository.repo`` are optional because the router has
never validated them: the frontend parses a repository URL and writes both, and
a tool saved without them still tests its connection as the authenticated user.
"""

from rhesis.backend.app.services.tool.providers._common import ApiTokenAuth, api_token_field
from rhesis.backend.app.services.tool.providers.spec import (
    FieldStore,
    ProviderField,
    ProviderManifest,
    ToolAction,
    Transport,
)
from rhesis.backend.app.services.tool.rest.github import GitHubRestClient

# GitHub's form for a fine-grained token, filled in with what Rhesis needs.
_NEW_TOKEN_URL = (
    "https://github.com/settings/personal-access-tokens/new"
    "?name=Rhesis&expires_in=365&contents=read&issues=write"
)

MANIFEST = ProviderManifest(
    key="github",
    display_name="GitHub",
    description="Import files and docs from your repositories, and create issues from Rhesis tasks",
    auth_methods=(
        ApiTokenAuth(
            label="Personal access token",
            help_url=_NEW_TOKEN_URL,
        ),
    ),
    fields=(
        api_token_field(
            "GITHUB_PERSONAL_ACCESS_TOKEN",
            label="Personal access token",
            help_text=(
                "On GitHub, choose who owns the repositories, then pick them under "
                "Repository access. Otherwise the token only opens public ones."
            ),
            help_url=_NEW_TOKEN_URL,
        ),
        ProviderField(
            key="repository.owner",
            # The form shows one box for both parts and splits what is pasted.
            label="Repository",
            store=FieldStore.METADATA,
            required=False,
            placeholder="https://github.com/owner/repo",
            help_text="Where Rhesis creates issues. Leave blank to choose one each time.",
        ),
        ProviderField(
            key="repository.repo",
            label="Repository name",
            store=FieldStore.METADATA,
            required=False,
        ),
    ),
    actions={
        ToolAction.CREATE_TICKET: Transport.REST,
        ToolAction.EXTRACT: Transport.REST,
        ToolAction.TEST_CONNECTION: Transport.REST,
    },
    rest_client=lambda c, _metadata: GitHubRestClient(
        token=c.get("GITHUB_PERSONAL_ACCESS_TOKEN", "")
    ),
    mcp_template="github.json.j2",
)
