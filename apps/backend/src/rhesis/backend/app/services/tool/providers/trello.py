"""Trello provider manifest."""

from typing import Any, Dict

from rhesis.backend.app.services.tool.providers._common import ApiTokenAuth, api_token_field
from rhesis.backend.app.services.tool.providers.spec import (
    ProviderManifest,
    ToolAction,
    Transport,
)
from rhesis.backend.app.services.tool.rest.trello import TrelloRestClient

# Identifies Rhesis to Trello. Not a secret: Trello puts it in links and web pages.
_RHESIS_KEY = "79f7dd57f9ef86402e26bf96e1efd184"
_NEW_TOKEN_URL = (
    "https://trello.com/1/authorize"
    f"?key={_RHESIS_KEY}&name=Rhesis&scope=read&expiration=never&response_type=token"
)


def _client(credentials: Dict[str, str], _metadata: Dict[str, Any]) -> TrelloRestClient:
    # A token only works with the key it was made for. Older connections have their own,
    # until someone replaces the token: a new one is made for the Rhesis key.
    return TrelloRestClient(
        api_key=credentials.get("TRELLO_API_KEY") or _RHESIS_KEY,
        token=credentials.get("TRELLO_TOKEN", ""),
    )


MANIFEST = ProviderManifest(
    key="trello",
    display_name="Trello",
    description="Import boards and cards from Trello into your knowledge base",
    auth_methods=(ApiTokenAuth(label="Token", help_url=_NEW_TOKEN_URL),),
    fields=(
        api_token_field(
            "TRELLO_TOKEN",
            label="Token",
            help_text="On Trello, click Allow, then paste the token here.",
            help_url=_NEW_TOKEN_URL,
        ),
    ),
    actions={
        ToolAction.EXTRACT: Transport.REST,
        ToolAction.TEST_CONNECTION: Transport.REST,
    },
    rest_client=_client,
)
