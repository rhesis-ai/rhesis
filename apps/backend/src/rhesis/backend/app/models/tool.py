import json

from sqlalchemy import Column, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from rhesis.backend.app.models.audit_policy import AuditPolicy
from rhesis.backend.app.utils.encryption import EncryptedString

from .base import Base
from .guid import GUID
from .mixins import OrganizationAndUserMixin, ProjectMixin


class Tool(Base, ProjectMixin, OrganizationAndUserMixin):
    __tablename__ = "tool"
    __audit__ = AuditPolicy(plain=("description", "tool_metadata"))

    # Basic information
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)

    # Tool configuration
    tool_provider_type_id = Column(GUID(), ForeignKey("type_lookup.id"), nullable=False)
    status_id = Column(GUID(), ForeignKey("status.id"), nullable=True)

    # Authentication credentials (encrypted JSON containing all auth data)
    # Examples: {"NOTION_TOKEN": "ntn_abc..."} or
    credentials = Column(EncryptedString(), nullable=False)

    # Set when the tool was connected with OAuth (encrypted JSON): what renews the
    # access token in ``credentials``. See services/tool/oauth.py.
    oauth = Column(EncryptedString(), nullable=True)

    tool_metadata = Column(JSONB, nullable=True, default=None)

    # Relationships
    tool_provider_type = relationship(
        "TypeLookup", foreign_keys=[tool_provider_type_id], back_populates="tool_provider_types"
    )
    status = relationship("Status", foreign_keys=[status_id], back_populates="tools")

    user = relationship("User", foreign_keys="[Tool.user_id]", back_populates="tools")
    organization = relationship(
        "Organization", foreign_keys="[Tool.organization_id]", back_populates="tools"
    )

    @property
    def auth_kind(self) -> str:
        """How the tool is connected, as an ``AuthKind`` value."""
        return "oauth2" if self.oauth else "api_token"

    @property
    def needs_write_approval(self) -> bool:
        """Whether the person approved reading only. What a pasted token allows is not known."""
        return bool(self.oauth) and not json.loads(self.oauth).get("write", False)
