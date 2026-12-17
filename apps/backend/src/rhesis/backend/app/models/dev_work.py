from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from rhesis.backend.app.constants import DevWorkStatus, WorkItemRole
from rhesis.backend.app.models.audit_policy import NOT_AUDITED, AuditPolicy
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.mixins import (
    ActivityTrackableMixin,
    OrganizationMixin,
    ProjectMixin,
)

ACTIVE_GROUP_INDEX = "uq_dev_work_active_group"


def _values_check(column: str, enum_cls, name: str) -> CheckConstraint:
    values = ",".join(f"'{member.value}'" for member in enum_cls)
    return CheckConstraint(f"{column} IN ({values})", name=name)


class DevWork(Base, ActivityTrackableMixin, ProjectMixin, OrganizationMixin):
    """One group of work a coding agent does: the runs and everything it created on one
    checkout and git branch. Rhesis opens and joins it on its own; nobody names it."""

    __tablename__ = "dev_work"
    __audit__ = AuditPolicy(resource="dev_work", plain=("repo", "branch"), label="branch")
    __table_args__ = (
        Index("ix_dev_work_project_user_status", "project_id", "user_id", "status"),
        # One active group per user, project, checkout and branch, even when two first
        # writes race; a missing checkout id counts as one value.
        Index(
            ACTIVE_GROUP_INDEX,
            "user_id",
            "project_id",
            "branch",
            text("coalesce(repo->>'checkout_id', '')"),
            unique=True,
            postgresql_where=text("status = 'active' AND deleted_at IS NULL"),
        ),
        _values_check("status", DevWorkStatus, "ck_dev_work_status"),
    )

    user_id = Column(GUID(), ForeignKey("user.id"), nullable=False, index=True)
    status = Column(
        String(16),
        nullable=False,
        default=DevWorkStatus.ACTIVE.value,
        server_default=DevWorkStatus.ACTIVE.value,
    )
    # {"name", "key", "remote_url", "checkout_id"}; key is the normalised remote.
    repo = Column(JSONB, nullable=False)
    branch = Column(String(200), nullable=False)

    user = relationship("User", foreign_keys=[user_id])
    items = relationship("DevWorkItem", back_populates="dev_work", passive_deletes=True)


class DevWorkItem(Base, ProjectMixin, OrganizationMixin):
    """Something the group created or used, so discard knows what to delete."""

    __tablename__ = "dev_work_item"
    # Bookkeeping: the created entity's own row is what the audit log records.
    __audit__ = NOT_AUDITED
    __table_args__ = (
        UniqueConstraint("dev_work_id", "entity_type", "entity_id", name="uq_dev_work_item_entity"),
        _values_check("role", WorkItemRole, "ck_dev_work_item_role"),
    )

    dev_work_id = Column(GUID(), ForeignKey("dev_work.id", ondelete="CASCADE"), nullable=False)
    entity_type = Column(String(64), nullable=False)
    entity_id = Column(GUID(), nullable=False)
    role = Column(String(8), nullable=False)

    dev_work = relationship("DevWork", back_populates="items")
