from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from rhesis.backend.app.constants import (
    ApprovalMode,
    DevSessionStatus,
    SessionEventKind,
    SessionItemRole,
)
from rhesis.backend.app.models.audit_policy import NOT_AUDITED, AuditPolicy
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.mixins import (
    ActivityTrackableMixin,
    CommentsMixin,
    OrganizationMixin,
    ProjectMixin,
)


def _values_check(column: str, enum_cls, name: str) -> CheckConstraint:
    values = ",".join(f"'{member.value}'" for member in enum_cls)
    return CheckConstraint(f"{column} IN ({values})", name=name)


class DevSession(Base, ActivityTrackableMixin, ProjectMixin, OrganizationMixin, CommentsMixin):
    """One piece of work a coding agent does for one request: the plan, the budget, the
    timeline, and everything it created."""

    __tablename__ = "dev_session"
    __audit__ = AuditPolicy(
        resource="dev_session", content=("request", "plan"), plain=("repo",), label="title"
    )
    __table_args__ = (
        Index("ix_dev_session_project_created", "project_id", "created_at"),
        _values_check("status", DevSessionStatus, "ck_dev_session_status"),
        _values_check("approval_mode", ApprovalMode, "ck_dev_session_approval_mode"),
    )

    user_id = Column(GUID(), ForeignKey("user.id"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    request = Column(Text, nullable=False)
    status = Column(
        String(16),
        nullable=False,
        default=DevSessionStatus.ACTIVE.value,
        server_default=DevSessionStatus.ACTIVE.value,
    )
    # {"name", "key", "remote_url"}; key is the normalised remote.
    repo = Column(JSONB, nullable=False)
    approval_mode = Column(
        String(16),
        nullable=False,
        default=ApprovalMode.PLAN.value,
        server_default=ApprovalMode.PLAN.value,
    )
    budget_usd = Column(Numeric(10, 4), nullable=True)
    plan = Column(JSONB, nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", foreign_keys=[user_id])
    items = relationship("DevSessionItem", back_populates="dev_session", passive_deletes=True)
    events = relationship("DevSessionEvent", back_populates="dev_session", passive_deletes=True)


class DevSessionItem(Base, ProjectMixin, OrganizationMixin):
    """Something a session created or used, so keep and discard know what to act on."""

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


class DevSessionEvent(Base, ProjectMixin, OrganizationMixin):
    """One entry on a session's timeline."""

    __tablename__ = "dev_session_event"
    # The timeline is itself a log of what happened in the session.
    __audit__ = NOT_AUDITED
    __table_args__ = (
        Index("ix_dev_session_event_session_created", "dev_session_id", "created_at"),
        _values_check("kind", SessionEventKind, "ck_dev_session_event_kind"),
    )

    dev_session_id = Column(
        GUID(), ForeignKey("dev_session.id", ondelete="CASCADE"), nullable=False
    )
    kind = Column(String(16), nullable=False)
    data = Column(JSONB, nullable=False)
    # The run or comparison the event is about.
    entity_type = Column(String(64), nullable=True)
    entity_id = Column(GUID(), nullable=True)

    dev_session = relationship("DevSession", back_populates="events")
