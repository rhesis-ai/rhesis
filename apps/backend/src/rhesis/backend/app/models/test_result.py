from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    SmallInteger,
    Text,
    inspect,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import object_session, relationship

from rhesis.backend.app.constants import AnnotationTarget
from rhesis.backend.app.models.audit_policy import NOT_AUDITED

from .base import Base
from .guid import GUID
from .mixins import (
    AnnotationsMixin,
    CommentsMixin,
    CountsMixin,
    EmbeddableMixin,
    FilesMixin,
    ProjectMixin,
    TagsMixin,
    TasksMixin,
)


class TestResult(
    Base,
    EmbeddableMixin,
    ProjectMixin,
    TagsMixin,
    CommentsMixin,
    TasksMixin,
    CountsMixin,
    FilesMixin,
    AnnotationsMixin,
):
    __tablename__ = "test_result"
    __audit__ = NOT_AUDITED  # high-volume results
    __table_args__ = (
        CheckConstraint(
            "execution IN ('not_run','running','ok','error','cancelled')",
            name="ck_test_result_execution",
        ),
        CheckConstraint(
            "verdict IS NULL OR verdict IN ('pass','fail','inconclusive')",
            name="ck_test_result_verdict",
        ),
        # The invariant the model exists to express: a verdict means
        # something only once execution succeeded. See app/outcomes.py.
        CheckConstraint(
            "(execution = 'ok') = (verdict IS NOT NULL)",
            name="ck_test_result_verdict_requires_ok",
        ),
        # Covers the per-run outcome counts (result_processor.get_test_statistics*) and the
        # tenant filters, so they read the index alone instead of the wide JSONB rows.
        Index(
            "ix_test_result_run_outcomes",
            "test_run_id",
            postgresql_include=[
                "execution",
                "verdict",
                "organization_id",
                "project_id",
                "deleted_at",
            ],
        ),
        Index("ix_test_result_run_test_repeat", "test_run_id", "test_id", "repeat_index"),
    )

    _annotations_entity_type = AnnotationTarget.TEST_RESULT

    test_run_id = Column(GUID(), ForeignKey("test_run.id"))
    test_id = Column(GUID(), ForeignKey("test.id"), index=True)
    # Which repeat of the test within its run, from 0.
    repeat_index = Column(SmallInteger, nullable=False, default=0, server_default="0")
    status_id = Column(GUID(), ForeignKey("status.id"), index=True)
    original_status_id = Column(GUID(), ForeignKey("status.id"), nullable=True)
    # Source of truth for aggregation -- see app/outcomes.py. `status_id`
    # (Pass/Fail/Error) stays alongside these as a display/review artefact;
    # nothing should derive an outcome from it going forward.
    execution = Column(Text, nullable=False, server_default="not_run")
    verdict = Column(Text)
    test_output = Column(JSONB)
    # The test as it ran (``rhesis.sdk.spec.TestSpec``); its verdicts are metric_result rows.
    test_spec = Column(JSONB)
    user_id = Column(GUID(), ForeignKey("user.id"))
    organization_id = Column(GUID(), ForeignKey("organization.id"), index=True)
    test_run = relationship("TestRun", back_populates="test_results")
    user = relationship("User", back_populates="test_results")
    status = relationship("Status", back_populates="test_results", foreign_keys=[status_id])
    original_status = relationship("Status", foreign_keys=[original_status_id])
    organization = relationship("Organization", back_populates="test_results")
    test = relationship("Test", back_populates="test_results")

    def to_searchable_text(self) -> str:
        """
        Generate searchable text from test result fields for embeddings and full-text search.
        Extracts relevant information from test_output, status, and evaluator reasoning.
        """
        return " ".join(filter(None, [self.searchable_base_text(), *self._metric_reasons()]))

    def searchable_base_text(self) -> str:
        """The searchable text without metric reasons, which live on metric_result rows."""
        content = []

        if self.status:
            content.append(self.status.name)

        if self.test_output:
            if isinstance(self.test_output, dict):
                # Extract common output fields
                output_text = self.test_output.get("response") or self.test_output.get("output")
                if output_text:
                    content.append(str(output_text))
                else:
                    # Fallback: stringify all values if known keys are missing
                    content.append(" ".join(str(v) for v in self.test_output.values() if v))
            else:
                content.append(str(self.test_output))

        return " ".join(filter(None, content)).strip()

    def _metric_reasons(self) -> list:
        """Each metric's reason (e.g. a judge explaining a failure), from its metric_result row."""
        from rhesis.backend.app.models.metric_result import MetricResult

        session = object_session(self)
        # A row being inserted has no metric rows yet; they are added to its job as written.
        if session is None or self.id is None or inspect(self).pending:
            return []
        # On the connection, not the session: this also runs inside a flush (embedding events).
        reasons = session.connection().scalars(
            select(MetricResult.reason)
            .where(
                MetricResult.test_result_id == self.id,
                MetricResult.unit_index.is_(None),
                MetricResult.reason.isnot(None),
                MetricResult.deleted_at.is_(None),
            )
            .order_by(MetricResult.metric_name)
        )
        return list(dict.fromkeys(reasons))
