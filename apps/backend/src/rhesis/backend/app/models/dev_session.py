from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from rhesis.backend.app.constants import DevSessionStatus, SessionItemRole
from rhesis.backend.app.models.audit_policy import NOT_AUDITED, AuditPolicy
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.mixins import (
    ActivityTrackableMixin,
    OrganizationMixin,
    ProjectMixin,
)


def _values_check(column: str, enum_cls, name: str) -> CheckConstraint:
    values = ",".join(f"'{member.value}'" for member in enum_cls)
    return CheckConstraint(f"{column} IN ({values})", name=name)


class DevSession(Base, ActivityTrackableMixin, ProjectMixin, OrganizationMixin):
    """One group of work a coding agent does: the runs and everything it created on one
    checkout and git branch. Rhesis opens and joins it on its own; nobody names it."""

    __tablename__ = "dev_session"
    __audit__ = AuditPolicy(resource="dev_session", plain=("repo", "branch"), label="title")
    __table_args__ = (
        Index("ix_dev_session_project_user_status", "project_id", "user_id", "status"),
        _values_check("status", DevSessionStatus, "ck_dev_session_status"),
    )

    user_id = Column(GUID(), ForeignKey("user.id"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    status = Column(
        String(16),
        nullable=False,
        default=DevSessionStatus.ACTIVE.value,
        server_default=DevSessionStatus.ACTIVE.value,
    )
    # {"name", "key", "remote_url", "checkout_id"}; key is the normalised remote.
    repo = Column(JSONB, nullable=False)
    branch = Column(String(200), nullable=False)

    user = relationship("User", foreign_keys=[user_id])
    items = relationship("DevSessionItem", back_populates="dev_session", passive_deletes=True)


class DevSessionItem(Base, ProjectMixin, OrganizationMixin):
    """Something the group created or used, so discard knows what to delete."""

    __tablename__ = "dev_session_item"
    # Bookkeeping: the created entity's own row is what the audit log records.
    __audit__ = NOT_AUDITED
    __table_args__ = (
        UniqueConstraint(
            "dev_session_id", "entity_type", "entity_id", name="uq_dev_session_item_entity"
        ),
        _values_check("role", SessionItemRole, "ck_dev_session_item_role"),
    )

    dev_session_id = Column(
        GUID(), ForeignKey("dev_session.id", ondelete="CASCADE"), nullable=False
    )
    entity_type = Column(String(64), nullable=False)
    entity_id = Column(GUID(), nullable=False)
    role = Column(String(8), nullable=False)

    dev_session = relationship("DevSession", back_populates="items")
