from sqlalchemy import (
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    String,
    Table,
    Text,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from rhesis.backend.app.models.audit_policy import AuditLink, AuditPolicy
from rhesis.backend.app.schemas.metric_types import ThresholdOperator

from .base import Base
from .guid import GUID
from .mixins import (
    ActivityTrackableMixin,
    CommentsMixin,
    CountsMixin,
    OrganizationMixin,
    ProjectMixin,
    TagsMixin,
    TasksMixin,
    UserOwnedMixin,
)

# Association table for requirement and metric
requirement_metric_association = Table(
    "requirement_metric",
    Base.metadata,
    Column("requirement_id", GUID(), ForeignKey("requirement.id"), primary_key=True),
    Column("metric_id", GUID(), ForeignKey("metric.id"), primary_key=True),
    Column("user_id", GUID(), ForeignKey("user.id"), nullable=False),
    Column("organization_id", GUID(), ForeignKey("organization.id"), nullable=False),
    # Made by the sync of a test set file, which also takes it back.
    Column("from_file", Boolean, nullable=False, server_default=false()),
    info={
        "audit": AuditLink(
            owner="metric", owner_id="metric_id", field="requirements", linked_id="requirement_id"
        )
    },
)

# Frozen migration alembic/utils/metric_sync.py imports this name directly
# (rhesis.backend.app.models.metric.behavior_metric_association) — keep it valid.
behavior_metric_association = requirement_metric_association


class Metric(
    Base,
    ActivityTrackableMixin,
    ProjectMixin,
    TagsMixin,
    UserOwnedMixin,
    OrganizationMixin,
    CommentsMixin,
    TasksMixin,
    CountsMixin,
):
    __tablename__ = "metric"
    __audit__ = AuditPolicy(
        plain=(
            "description",
            "evaluation_prompt",
            "evaluation_steps",
            "reasoning",
            "explanation",
            "categories",
            "passing_categories",
            "config",
            "content_hash",
        )
    )
    __table_args__ = (
        Index("ix_metric_org_created", "organization_id", "created_at"),
        Index(
            "uq_metric_version",
            "project_id",
            "content_hash",
            unique=True,
            postgresql_where=text("content_hash IS NOT NULL"),
        ),
    )

    name = Column(String, nullable=False)
    description = Column(Text)
    evaluation_prompt = Column(Text, nullable=False)
    evaluation_steps = Column(Text)
    reasoning = Column(Text)
    score_type = Column(String, nullable=False)
    min_score = Column(Float)
    max_score = Column(Float)
    reference_score = Column(String)  # @deprecated: kept for transition, use categories instead
    categories = Column(JSONB)  # List of valid categories for categorical metrics
    passing_categories = Column(JSONB)  # List of categories that indicate pass
    threshold = Column(Float)
    threshold_operator = Column(String, default=ThresholdOperator.GREATER_THAN_OR_EQUAL.value)
    explanation = Column(Text)
    ground_truth_required = Column(Boolean, default=False)
    context_required = Column(Boolean, default=False)
    class_name = Column(String)  # useful if type is custom code or framework
    evaluation_examples = Column(String)
    # Settings of the metric's class, passed to it when it is built (e.g. a trajectory
    # metric's match mode), and under "target" what the metric judges.
    config = Column(JSONB)
    # For a metric defined in a test set's file: a hash of its name and settings. Each edited
    # version is its own row. Set only when the file is synced, not client-settable.
    content_hash = Column(String(64), nullable=True)

    # Foreign keys
    metric_type_id = Column(GUID(), ForeignKey("type_lookup.id"))
    status_id = Column(GUID(), ForeignKey("status.id"))
    assignee_id = Column(GUID(), ForeignKey("user.id"))
    owner_id = Column(GUID(), ForeignKey("user.id"))
    model_id = Column(GUID(), ForeignKey("model.id"), nullable=True)
    backend_type_id = Column(GUID(), ForeignKey("type_lookup.id"))
    # The saved target the metric follows; its config.target is kept in step with it.
    saved_target_id = Column(
        GUID(), ForeignKey("saved_target.id", ondelete="RESTRICT"), nullable=True, index=True
    )

    # Relationships
    metric_type = relationship(
        "TypeLookup", foreign_keys=[metric_type_id], back_populates="metrics"
    )
    status = relationship("Status", back_populates="metrics")
    assignee = relationship("User", foreign_keys=[assignee_id], back_populates="assigned_metrics")
    owner = relationship("User", foreign_keys=[owner_id], back_populates="owned_metrics")
    model = relationship("Model", back_populates="metrics")
    backend_type = relationship(
        "TypeLookup", foreign_keys=[backend_type_id], back_populates="backend_types"
    )
    requirements = relationship(
        "Requirement", secondary=requirement_metric_association, back_populates="metrics"
    )
    test_sets = relationship("TestSet", secondary="test_set_metric", back_populates="metrics")
    saved_target = relationship("SavedTarget", back_populates="metrics")
    # The metric's own tuning test set (TestSet.metric_id), distinct from the
    # many-to-many `test_sets` above. viewonly: services/metric_tuning writes
    # TestSet.metric_id directly.
    tuning_test_set = relationship(
        "TestSet",
        foreign_keys="[TestSet.metric_id]",
        uselist=False,
        viewonly=True,
    )
