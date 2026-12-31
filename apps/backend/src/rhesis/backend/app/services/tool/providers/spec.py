"""Declarative description of a tool provider.

Every fact that used to be a per-provider ``if`` lives here as data: which
credential and metadata fields a provider needs, how each one is validated and
normalized, which fields survive a partial update, and which transport serves
each action.

The pattern is the one already used by
:mod:`rhesis.backend.app.services.tool.actions` -- a table instead of a switch.
This module widens it from routing to the whole provider definition, so adding
a provider is one file rather than edits scattered across the router, the
credential merger, the seed data and the frontend drawer.

:class:`ToolAction` and :class:`Transport` live here rather than in ``actions``
so that ``actions.route`` can read the registry without a circular import.

Nothing here knows about HTTP. Validation raises :class:`ProviderFieldError`,
and the router maps that to a 400; the MCP and REST layers call the same
helpers without a request in scope.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from enum import Enum
from typing import Any, Callable, Dict, Mapping, Optional, Tuple, Union


class ToolAction(str, Enum):
    """A user-facing operation a tool can perform."""

    TEST_CONNECTION = "test_connection"
    EXTRACT = "extract"
    CREATE_TICKET = "create_ticket"


class Transport(str, Enum):
    """How an action is carried out."""

    REST = "rest"
    MCP = "mcp"


class FieldStore(str, Enum):
    """Which column on ``Tool`` a field is persisted in."""

    #: Encrypted JSON blob. Anything secret, plus the few non-secret values
    #: (org name, instance URL) that historically shipped alongside a token.
    CREDENTIALS = "credentials"
    #: Plain JSONB. Scoping values the user picks, such as a repo or workspace.
    METADATA = "metadata"


class AuthKind(str, Enum):
    """How a connection obtains its credential.

    ``redirect_token`` is not implemented yet. It is named here because the
    serialized contract the frontend branches on must be stable first.
    """

    API_TOKEN = "api_token"
    OAUTH2 = "oauth2"
    REDIRECT_TOKEN = "redirect_token"


class ProviderFieldError(ValueError):
    """A provider field is missing or malformed.

    Carries the exact user-facing sentence. The router turns it into a 400
    verbatim, so these strings are part of the API contract and are asserted by
    tests.
    """


@dataclass(frozen=True)
class FieldMessages:
    """Overrides for the generated validation sentences.

    Defaults read ``"<Provider> integrations require '<KEY>'"`` and
    ``"<Provider> '<KEY>' must be a non-empty string"``. A provider overrides
    only where its existing wording differs, so no error text changes.
    """

    missing: Optional[str] = None
    invalid: Optional[str] = None
    #: Used when a nested metadata field's parent object is absent entirely,
    #: e.g. GitLab's ``project`` before ``project.namespace`` can be read.
    container_missing: Optional[str] = None


@dataclass(frozen=True)
class ProviderField:
    """One value a provider needs from the user."""

    key: str
    label: str
    store: FieldStore
    required: bool = True
    secret: bool = False
    #: Keep the stored value when an update leaves this field blank. Set on
    #: anything the user is not asked to retype on every edit: instance URLs,
    #: org names, and the second half of a two-part credential.
    preserve_on_update: bool = False
    placeholder: str = ""
    help_text: str = ""
    #: The provider's page where people create this value.
    help_url: str = ""
    #: Raises :class:`ValueError` with a user-facing message. The raised text is
    #: used as-is, so a validator owns its own wording.
    validate: Optional[Callable[[str], None]] = None
    #: Returns the value to persist. Runs before validation.
    normalize: Optional[Callable[[str], str]] = None
    messages: FieldMessages = dataclass_field(default_factory=FieldMessages)

    @property
    def leaf(self) -> str:
        """Last segment of a dotted key: ``project.namespace`` -> ``namespace``."""
        return self.key.rsplit(".", 1)[-1]

    @property
    def path(self) -> Tuple[str, ...]:
        """Dotted key split into segments."""
        return tuple(self.key.split("."))


@dataclass(frozen=True)
class ApiTokenAuth:
    """Connect by pasting a credential issued in the provider's own UI."""

    kind: AuthKind = AuthKind.API_TOKEN
    label: str = "API token"
    help_url: str = ""
    #: False where only an approved connection can create issues.
    creates_issues: bool = True


@dataclass(frozen=True)
class OAuth2Auth:
    """Connect by approving Rhesis on the provider's own page.

    For providers whose authorization server registers clients on its own, so no
    client id has to be configured. See ``services/tool/oauth.py``.
    """

    issuer: str
    #: What the token is for (RFC 8707): the provider's MCP server.
    resource: str
    scope: str
    #: The credential field the access token is stored under.
    credential_key: str
    label: str
    help_url: str = ""
    kind: AuthKind = AuthKind.OAUTH2
    #: What to ask for instead when Rhesis also has to write. Empty when it never does.
    write_resource: str = ""
    write_scope: str = ""
    #: Register once for everyone, where a provider limits how often we may register.
    #: Not by default: some providers end a person's earlier connection when they
    #: approve the same client again.
    shares_registration: bool = False

    def resource_for(self, write: bool) -> str:
        return self.write_resource if write else self.resource


#: The first method is the one the UI leads with.
AuthMethod = Union[ApiTokenAuth, OAuth2Auth]


@dataclass(frozen=True)
class ProviderManifest:
    """Everything the platform knows about one tool provider."""

    key: str
    display_name: str
    description: str
    auth_methods: Tuple[AuthMethod, ...]
    fields: Tuple[ProviderField, ...]
    actions: Mapping[ToolAction, Transport]
    #: Jinja template under ``sdk/.../agents/mcp/provider_templates/``. Only set
    #: for providers that serve at least one action over MCP.
    mcp_template: Optional[str] = None
    #: Builds the REST client from a credentials mapping. Only set for
    #: providers that serve at least one action over REST.
    #: Called with the credentials and the tool's metadata.
    rest_client: Optional[Callable[[Dict[str, str], Dict[str, Any]], Any]] = None

    def fields_in(self, store: FieldStore) -> Tuple[ProviderField, ...]:
        return tuple(f for f in self.fields if f.store is store)

    def field(self, key: str) -> Optional[ProviderField]:
        for candidate in self.fields:
            if candidate.key == key:
                return candidate
        return None

    @property
    def oauth(self) -> Optional[OAuth2Auth]:
        return next((m for m in self.auth_methods if isinstance(m, OAuth2Auth)), None)

    def serialize(self) -> dict[str, Any]:
        """Shape returned by ``GET /tools/providers``.

        Drives the tile grid and every form field on the frontend, replacing the
        constants that used to be duplicated in ``config/tool-providers.tsx`` and
        ``ToolConnectionDrawer.tsx``.
        """
        return {
            "key": self.key,
            "display_name": self.display_name,
            "description": self.description,
            "auth_methods": [
                {
                    "kind": method.kind.value,
                    "label": method.label,
                    "help_url": method.help_url,
                    # For a provider that needs a registered client, this will
                    # say whether the deployment has one.
                    "available": True,
                    "creates_issues": getattr(method, "creates_issues", True),
                }
                for method in self.auth_methods
            ],
            "fields": [
                {
                    "key": f.key,
                    "label": f.label,
                    "store": f.store.value,
                    "required": f.required,
                    "secret": f.secret,
                    "preserve_on_update": f.preserve_on_update,
                    "placeholder": f.placeholder,
                    "help_text": f.help_text,
                    "help_url": f.help_url,
                }
                for f in self.fields
            ],
            "actions": sorted(action.value for action in self.actions),
        }
