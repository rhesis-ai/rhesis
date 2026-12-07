import os
from enum import Enum


class AuthProviderType(str, Enum):
    """Authentication provider types for user accounts."""

    EMAIL = "email"
    GOOGLE = "google"
    GITHUB = "github"
    MICROSOFT = "microsoft"
    OIDC = "oidc"
    UNKNOWN = "unknown"


# Refresh token configuration
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("JWT_REFRESH_TOKEN_EXPIRE_DAYS", 7))  # fallback to 7 days

# Absolute session lifetime cap (days). Even an actively-used session must
# re-authenticate once its refresh-token family is this old, regardless of the
# sliding inactivity window. Bounds how long a single login can live.
AUTH_ABSOLUTE_SESSION_MAX_DAYS = int(os.getenv("AUTH_ABSOLUTE_SESSION_MAX_DAYS", 30))

# Auth Messages
UNAUTHORIZED_MESSAGE = "Authentication required"


class OAuthScope(str, Enum):
    """Scopes the authorization server grants. ``full`` and ``read`` match
    ``capabilities_for_oauth_scope``; ``models`` is the local-instance link only."""

    FULL = "full"
    READ = "read"
    MODELS = "models"


class OAuthGrantType(str, Enum):
    AUTHORIZATION_CODE = "authorization_code"
    REFRESH_TOKEN = "refresh_token"


class OAuthError(str, Enum):
    """RFC 6749 error codes the authorization server returns."""

    INVALID_REQUEST = "invalid_request"
    INVALID_CLIENT = "invalid_client"
    INVALID_GRANT = "invalid_grant"
    INVALID_SCOPE = "invalid_scope"
    INVALID_TARGET = "invalid_target"
    ACCESS_DENIED = "access_denied"
    UNSUPPORTED_GRANT_TYPE = "unsupported_grant_type"
    UNSUPPORTED_RESPONSE_TYPE = "unsupported_response_type"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"


#: Refresh-token rows minted for an OAuth grant carry ``client_id = "oauth:<grant id>"``.
OAUTH_REFRESH_CLIENT_PREFIX = "oauth:"
#: ``token.issued_for`` of a local instance's cloud-link key; the next link replaces it.
LOCAL_INSTANCE_ISSUED_FOR = "local_instance"
LOCAL_INSTANCE_KEY_DAYS = 90
#: Everything a local instance calls on the cloud with that key: the default model and
#: the key check. Authentication refuses the key anywhere else, since a capability such
#: as service:create would also cover test generation and MCP queries.
LOCAL_INSTANCE_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/services/generate/content"),
        ("POST", "/services/generate/embedding"),
        ("GET", "/users/settings"),
    }
)
OAUTH_CODE_TTL_SECONDS = 60
OAUTH_PKCE_METHOD = "S256"
OAUTH_RESPONSE_TYPE = "code"


class AuthenticationMethod:
    SESSION = "session"
    BEARER = "bearer"
    JWT = "jwt"
