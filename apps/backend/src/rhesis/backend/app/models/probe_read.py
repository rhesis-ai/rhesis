from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, Integer, SmallInteger, String
from sqlalchemy.dialects.postgresql import JSONB

from rhesis.backend.app.constants import ProbePhase
from rhesis.backend.app.models.audit_policy import NOT_AUDITED
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.mixins import OrganizationMixin, ProjectMixin


class ProbeRead(Base, ProjectMixin, OrganizationMixin):
    """The state one probe read before or after one test of a run (contract 3.7)."""

    __tablename__ = "probe_read"
    # Written by runs; the run is what the audit log records.
    __audit__ = NOT_AUDITED
    __table_args__ = (
        Index("ix_probe_read_run_test_repeat", "test_run_id", "test_id", "repeat_index"),
        CheckConstraint(
            "phase IN ({})".format(",".join(f"'{phase.value}'" for phase in ProbePhase)),
            name="ck_probe_read_phase",
        ),
    )

    test_run_id = Column(GUID(), ForeignKey("test_run.id", ondelete="CASCADE"), nullable=False)
    test_result_id = Column(
        GUID(), ForeignKey("test_result.id", ondelete="SET NULL"), nullable=True
    )
    test_id = Column(GUID(), nullable=False)
    repeat_index = Column(SmallInteger, nullable=False, default=0)
    probe_name = Column(String(128), nullable=False)
    phase = Column(String(8), nullable=False)
    # Null when the read failed or was over the size limit.
    state = Column(JSONB, nullable=True)
    state_hash = Column(String(64), nullable=True)
    error = Column(String(1000), nullable=True)
    duration_ms = Column(Integer, nullable=True)
