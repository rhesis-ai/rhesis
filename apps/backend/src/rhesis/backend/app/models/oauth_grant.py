from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, String

from rhesis.backend.app.models.audit_policy import NOT_AUDITED
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID


class OAuthGrant(Base):
    """One user's consent to one OAuth client (a coding agent, the CLI, a local instance).

    Access tokens carry the grant id, and authentication rejects a token whose grant is
    revoked or newer than it, so revoking here takes effect on the next request. Not
    under RLS: it is read while authenticating, before a tenant is bound.
    """

    __tablename__ = "oauth_grant"
    # Rows change on every token refresh (last_used_at); consent is in the app log.
    __audit__ = NOT_AUDITED

    user_id = Column(GUID(), ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    # A client id is the URL of its metadata document.
    client_id = Column(String(2048), nullable=False)
    client_name = Column(String(255), nullable=False)
    scope = Column(String(255), nullable=False)
    # Tokens issued before this instant are refused.
    token_epoch = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None and self.deleted_at is None

    def revoke(self) -> None:
        now = datetime.now(timezone.utc)
        self.revoked_at = now
        self.token_epoch = now
