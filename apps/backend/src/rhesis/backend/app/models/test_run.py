from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import relationship

from rhesis.backend.app.constants import RunOrigin
from rhesis.backend.app.models.audit_policy import AuditPolicy
from rhesis.backend.app.models.guid import GUID

from .base import Base
from .mixins import (
    ActivityTrackableMixin,
    CommentsMixin,
    CountsMixin,
    OrganizationMixin,
    ProjectMixin,
    TagsMixin,
    TasksMixin,
)


class TestRun(
    Base,
    ActivityTrackableMixin,
    ProjectMixin,
    TagsMixin,
    OrganizationMixin,
    CommentsMixin,
    TasksMixin,
    CountsMixin,
):
    __tablename__ = "test_run"
    __audit__ = AuditPolicy(plain=("attributes", "run_config"))
    __table_args__ = (
        Index("ix_test_run_org_created", "organization_id", "created_at"),
        # Named apart from ix_test_run_schedule_id, the schedule table's own id index.
        Index("ix_test_run_by_schedule", "schedule_id"),
        Index("ix_test_run_project_origin_created", "project_id", "origin", "created_at"),
        CheckConstraint(
            "origin IN ({})".format(",".join(f"'{o.value}'" for o in RunOrigin)),
            name="ck_test_run_origin",
        ),
    )

    user_id = Column(GUID(), ForeignKey("user.id"), index=True)
    status_id = Column(GUID(), ForeignKey("status.id"), index=True)
    # Nullable: a re-score over production traces runs no endpoint and no test set.
    endpoint_id = Column(GUID(), ForeignKey("endpoint.id"), nullable=True, index=True)
    test_set_id = Column(GUID(), ForeignKey("test_set.id"), nullable=True, index=True)
    schedule_id = Column(
        GUID(), ForeignKey("test_run_schedule.id", ondelete="SET NULL"), nullable=True
    )
    # The settings the run executes with (services/run_config.py); the worker reads only this.
    run_config = Column(JSONB, nullable=True)
    # Optional FK to the experiment that resolved the parameters for this run.
    # ``ondelete='SET NULL'`` keeps run history intact when an experiment is
    # deleted -- the snapshot in ``attributes`` is still the source of truth
    # for what was actually executed.
    experiment_id = Column(
        GUID(),
        ForeignKey("experiment.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name = Column(String)
    attributes = Column(JSONB)
    # Where the run was started; a local run is never a baseline.
    origin = Column(
        String(16),
        nullable=False,
        default=RunOrigin.PLATFORM.value,
        server_default=RunOrigin.PLATFORM.value,
    )
    code_version_id = Column(
        GUID(), ForeignKey("code_version.id", ondelete="SET NULL"), nullable=True, index=True
    )
    surface_id = Column(GUID(), ForeignKey("agent_surface.id", ondelete="SET NULL"), nullable=True)
    dev_work_id = Column(
        GUID(), ForeignKey("dev_work.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id = Column(GUID(), ForeignKey("user.id"))
    assignee_id = Column(GUID(), ForeignKey("user.id"))

    # Relationship to status
    status = relationship("Status", back_populates="test_runs")

    # Relationship to user
    assignee = relationship("User", foreign_keys=[assignee_id], back_populates="assigned_test_runs")
    owner = relationship("User", foreign_keys=[owner_id], back_populates="owned_test_runs")

    # Relationship to user
    user = relationship("User", foreign_keys=[user_id], back_populates="test_runs")
    endpoint = relationship("Endpoint")
    test_set = relationship("TestSet")
    schedule = relationship("TestRunSchedule")
    test_results = relationship("TestResult", back_populates="test_run")
    organization = relationship("Organization", back_populates="test_runs")
    experiment = relationship(
        "Experiment", foreign_keys=[experiment_id], back_populates="test_runs"
    )
    code_version = relationship("CodeVersion", foreign_keys=[code_version_id])
    surface = relationship("AgentSurface", foreign_keys=[surface_id])

    # Comment relationship (polymorphic)
    comments = relationship(
        "Comment",
        primaryjoin=(
            "and_(Comment.entity_id == foreign(TestRun.id), Comment.entity_type == 'TestRun')"
        ),
        viewonly=True,
        uselist=True,
    )

    # Batch facts live in ``attributes``; these let a list filter search them like columns.
    @hybrid_property
    def batch_name(self):
        return (self.attributes or {}).get("batch_name")

    @batch_name.expression
    def batch_name(cls):
        return cls.attributes["batch_name"].astext

    @hybrid_property
    def batch_set_tag(self):
        return (self.attributes or {}).get("batch_set_tag")

    @batch_set_tag.expression
    def batch_set_tag(cls):
        return cls.attributes["batch_set_tag"].astext

    @property
    def experiment_summary(self):
        """Experiment card for API responses, from the parameters the run resolved."""
        from rhesis.backend.app.services.experiment import experiment_summary_dict

        return experiment_summary_dict(self.run_config)
