from sqlalchemy import Column, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from rhesis.backend.app.models.audit_policy import AuditPolicy
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.mixins import OrganizationAndUserMixin, ProjectMixin


class SavedTarget(Base, ProjectMixin, OrganizationAndUserMixin):
    """A named metric target in a project. Metrics that use it reference it by id, and an edit
    to it changes what every one of them judges. It holds what to judge, never a pass rule:
    each metric keeps its own."""

    __tablename__ = "saved_target"
    # Its own audit resource, though the metric capabilities guard it (AUDIT_ONLY_ACTIONS).
    __audit__ = AuditPolicy(resource="saved_target", plain=("description", "target"), label="name")
    __table_args__ = (
        Index(
            "uq_saved_target_project_name",
            "project_id",
            "name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    # A target as a metric's config.target holds it, without aggregate or min_share.
    target = Column(JSONB, nullable=False)
    updated_by_id = Column(GUID(), ForeignKey("user.id"), nullable=True)

    updated_by = relationship("User", foreign_keys=[updated_by_id])
    metrics = relationship("Metric", back_populates="saved_target")
