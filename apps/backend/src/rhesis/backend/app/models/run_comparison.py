from sqlalchemy import CheckConstraint, Column, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB

from rhesis.backend.app.constants import BaselineKind, ComparisonVerdict
from rhesis.backend.app.models.audit_policy import NOT_AUDITED
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.mixins import OrganizationMixin, ProjectMixin

_KINDS = ",".join(f"'{k.value}'" for k in (BaselineKind.PREVIOUS, BaselineKind.EXPLICIT))
_VERDICTS = ",".join(f"'{v.value}'" for v in ComparisonVerdict)


class RunComparison(Base, ProjectMixin, OrganizationMixin):
    """One run compared with its baseline against noise (contract 3.8)."""

    __tablename__ = "run_comparison"
    # Derived from two runs; the runs are what the audit log records.
    __audit__ = NOT_AUDITED
    __table_args__ = (
        CheckConstraint(f"baseline_kind IN ({_KINDS})", name="ck_run_comparison_baseline_kind"),
        CheckConstraint(f"verdict IN ({_VERDICTS})", name="ck_run_comparison_verdict"),
    )

    test_run_id = Column(
        GUID(), ForeignKey("test_run.id", ondelete="CASCADE"), nullable=False, index=True
    )
    baseline_run_id = Column(GUID(), ForeignKey("test_run.id", ondelete="CASCADE"), nullable=False)
    # What auto resolved to, never auto itself.
    baseline_kind = Column(String(16), nullable=False)
    dev_work_id = Column(
        GUID(), ForeignKey("dev_work.id", ondelete="SET NULL"), nullable=True, index=True
    )
    verdict = Column(String(24), nullable=False)
    # ComparisonMethod, so stored results stay readable if the method changes.
    method = Column(String(32), nullable=False)
    # The whole compare_runs output.
    result = Column(JSONB, nullable=False)
