"""Check a client-bound JWT against its API client's current state.

Registered with core's ``client_token_hook`` at bootstrap. A token is good while
its client is live and enabled and the token was issued at or after the client's
current ``token_epoch``. The client's state is cached briefly in Redis; every
write that changes it calls :func:`forget_client` so the next request reads the row.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.services.cache import RedisBackedCache
from rhesis.backend.app.services.redis_constants import RedisDatabase
from rhesis.backend.ee.api_clients.clients import AuthClient

_KEY_PREFIX = "auth_client_epoch:v1"
# Stored for a missing, deleted or disabled client.
_REFUSED = "refused"
_TTL_SECONDS = 30


class _ClientStateCache(RedisBackedCache):
    def __init__(self) -> None:
        super().__init__(
            redis_db=RedisDatabase.PERMISSION_CACHE,
            cache_name="AuthClientEpochCache",
            ttl=_TTL_SECONDS,
        )

    @staticmethod
    def key(organization_id: str, client_id: str) -> str:
        return f"{_KEY_PREFIX}:{organization_id}:{client_id}"

    def get(self, organization_id: str, client_id: str) -> str | None:
        self.initialize()
        return self._get(self.key(organization_id, client_id))

    def set(self, organization_id: str, client_id: str, value: str) -> None:
        self.initialize()
        self._set(self.key(organization_id, client_id), value)

    def forget(self, organization_id: str, client_id: str) -> None:
        self.initialize()
        self._delete(self.key(organization_id, client_id))


_cache = _ClientStateCache()


def _load_state(db: Session, organization_id: str, client_id: str) -> str:
    with temporary_project_scope(db, organization_id, "", ""):
        row = (
            db.query(AuthClient.token_epoch, AuthClient.disabled)
            .filter(
                AuthClient.organization_id == organization_id,
                AuthClient.client_id == client_id,
                AuthClient.deleted_at.is_(None),
            )
            .first()
        )
    if row is None or row.disabled:
        return _REFUSED
    return str(int(row.token_epoch.timestamp()))


def client_token_current(db: Session, organization_id: str, client_id: str, issued_at: int) -> bool:
    """True while the client is live and enabled and the token postdates its epoch."""
    state = _cache.get(organization_id, client_id)
    if state is None:
        state = _load_state(db, organization_id, client_id)
        _cache.set(organization_id, client_id, state)
    return state != _REFUSED and issued_at >= int(state)


def forget_client(organization_id: str, client_id: str) -> None:
    """Drop the cached state after the client's epoch, status or existence changes."""
    _cache.forget(str(organization_id), client_id)
