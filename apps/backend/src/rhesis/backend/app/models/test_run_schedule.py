from enum import Enum

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from rhesis.backend.app.models.audit_policy import AuditPolicy
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.mixins import OrganizationMixin, ProjectMixin


class ScheduleStatus(str, Enum):
    SCHEDULED = "Scheduled"
    PAUSED = "Paused"
    FINISHED = "Finished"


class TestRunSchedule(Base, ProjectMixin, OrganizationMixin):
    """Runs a test set, or every set carrying a tag, against an endpoint on a timetable.

    ``timetable`` holds when it runs and the dispatcher's bookkeeping (``next_run_at``,
    exceptions, skips); ``run_config`` is copied onto every run it starts.
    """

    __tablename__ = "test_run_schedule"
    __audit__ = AuditPolicy(plain=("timetable", "run_config"))
    __table_args__ = (
        CheckConstraint(
            "(test_set_id IS NULL) <> (test_set_tag IS NULL)",
            name="ck_test_run_schedule_one_target",
        ),
        # Keeps the dispatcher's per-minute scan to the live schedules.
        Index(
            "ix_test_run_schedule_scheduled",
            "id",
            postgresql_where=text("status = 'Scheduled' AND deleted_at IS NULL"),
        ),
    )

    endpoint_id = Column(GUID(), ForeignKey("endpoint.id"), nullable=False, index=True)
    test_set_id = Column(GUID(), ForeignKey("test_set.id"), nullable=True, index=True)
    test_set_tag = Column(String, nullable=True)
    # The owner: runs start as this user.
    user_id = Column(GUID(), ForeignKey("user.id"), nullable=True, index=True)
    status = Column(String, nullable=False, server_default=ScheduleStatus.SCHEDULED.value)
    timetable = Column(JSONB, nullable=False)
    run_config = Column(JSONB, nullable=True)

    endpoint = relationship("Endpoint")
    test_set = relationship("TestSet")
    user = relationship("User", foreign_keys=[user_id])

    @property
    def name(self) -> str:
        return (self.timetable or {}).get("name") or ""
