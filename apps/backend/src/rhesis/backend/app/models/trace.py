"""SQLAlchemy models for traces."""

from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import relationship

from rhesis.backend.app.constants import (
    ENDPOINT_ID_SPAN_ATTRIBUTE,
    AISpanAttributes,
    AnnotationTarget,
    SpanType,
)
from rhesis.backend.app.models.audit_policy import NOT_AUDITED
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.mixins import (
    AnnotationsMixin,
    CommentsMixin,
    EmbeddableMixin,
    FilesMixin,
    TagsMixin,
    TasksMixin,
)

if TYPE_CHECKING:
    pass


class Trace(
    Base,
    EmbeddableMixin,
    TagsMixin,
    CommentsMixin,
    TasksMixin,
    FilesMixin,
    AnnotationsMixin,
):
    """OpenTelemetry trace span model."""

    __tablename__ = "trace"
    __audit__ = NOT_AUDITED  # high-volume telemetry

    _annotations_entity_type = AnnotationTarget.TRACE

    # OpenTelemetry identifiers
    trace_id = Column(String(32), nullable=False, index=True)
    span_id = Column(String(16), nullable=False, index=True)
    parent_span_id = Column(String(16), nullable=True, index=True)
    # The trace id a span arrived with, if ingest moved its turn onto the conversation's trace.
    source_trace_id = Column(String(32), nullable=True)

    # Rhesis identifiers
    project_id = Column(
        GUID(), ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    organization_id = Column(GUID(), nullable=False, index=True)
    environment = Column(String(50), nullable=False)
    conversation_id = Column(String(255), nullable=True)

    # Test execution context (nullable - only set for test execution traces)
    test_run_id = Column(
        GUID(), ForeignKey("test_run.id", ondelete="SET NULL"), nullable=True, index=True
    )
    test_result_id = Column(
        GUID(), ForeignKey("test_result.id", ondelete="SET NULL"), nullable=True, index=True
    )
    test_id = Column(GUID(), ForeignKey("test.id", ondelete="SET NULL"), nullable=True, index=True)

    # Span metadata
    span_name = Column(String(255), nullable=False)
    span_kind = Column(String(20), nullable=False)
    # Set at ingest by services/telemetry/span_types.py; never null, "span" when untyped.
    span_type = Column(String(SpanType.MAX_LENGTH), nullable=False, server_default=SpanType.SPAN)
    # Names of the agent spans above this one, outermost first, and whether its parent is
    # missing from the trace. Kept by crud.telemetry.update_agent_paths at ingest and on span
    # moves; NULL on spans stored before either existed, until the backfill reaches them.
    agent_path = Column(ARRAY(Text), nullable=True)
    is_root = Column(Boolean, nullable=True)

    # Timing
    start_time = Column(DateTime(timezone=True), nullable=False, index=True)
    end_time = Column(DateTime(timezone=True), nullable=False)
    duration_ms = Column(Float, nullable=False)

    # Status
    status_code = Column(String(20), nullable=False)
    status_message = Column(Text, nullable=True)

    # Flexible data storage
    attributes = Column(JSONB, nullable=False, default=dict)
    events = Column(JSONB, nullable=False, default=list)
    links = Column(JSONB, nullable=False, default=list)
    resource = Column(JSONB, nullable=False, default=dict)

    # Processing metadata. The trace's enrichment is stored once, on its trace_usage row;
    # ``enriched_data`` reads it from there (models/trace_usage.py).
    processed_at = Column(DateTime(timezone=True), nullable=True)

    # Trace metrics evaluation
    trace_metrics = Column(JSONB, nullable=True)
    # Source of truth for this trace's pass/fail/error -- see app/outcomes.py.
    # `trace_metrics_status_id` stays alongside as the display/review artefact
    # and the column the traces list filters on; nothing should derive an
    # outcome from it going forward.
    execution = Column(Text, nullable=False, server_default="not_run")
    verdict = Column(Text)
    trace_metrics_status_id = Column(GUID(), ForeignKey("status.id"), nullable=True, index=True)
    trace_metrics_processed_at = Column(DateTime(timezone=True), nullable=True)

    original_status_id = Column(GUID(), ForeignKey("status.id"), nullable=True)

    def _get_status_id_for_match(self):
        """Traces compare annotations against trace_metrics_status_id."""
        return self.trace_metrics_status_id

    # Relationships
    project = relationship("Project", back_populates="traces")
    test_run = relationship("TestRun", foreign_keys=[test_run_id], backref="traces")
    test_result = relationship("TestResult", foreign_keys=[test_result_id], backref="traces")
    test = relationship("Test", foreign_keys=[test_id], backref="traces")
    trace_metrics_status = relationship("Status", foreign_keys=[trace_metrics_status_id])
    original_status = relationship("Status", foreign_keys=[original_status_id])

    # Composite indexes
    __table_args__ = (
        Index("idx_trace_project_time", "project_id", start_time.desc()),
        Index("idx_trace_project_span_type_time", "project_id", "span_type", start_time.desc()),
        Index("idx_trace_trace_id", "trace_id", "start_time"),
        Index("idx_trace_span_name_time", "span_name", start_time.desc()),
        Index("idx_trace_environment_time", "environment", start_time.desc()),
        Index("idx_trace_status_time", "status_code", start_time.desc()),
        Index("idx_trace_org_time", "organization_id", start_time.desc()),
        Index("idx_trace_org_created", "organization_id", "created_at"),
        Index("idx_trace_test_run", "test_run_id", start_time.desc()),
        Index("idx_trace_conversation", "conversation_id", start_time.desc()),
        Index(
            "idx_trace_unprocessed",
            "created_at",
            postgresql_where=(processed_at.is_(None)),
        ),
        Index(
            "idx_trace_attributes",
            "attributes",
            postgresql_using="gin",
            postgresql_ops={"attributes": "jsonb_path_ops"},
        ),
        Index(
            "ix_trace_source_trace_id",
            "source_trace_id",
            postgresql_where=text("source_trace_id IS NOT NULL"),
        ),
        # A project's newest roots (the target preview's traces) without reading every span.
        Index(
            "ix_trace_project_root_time",
            "project_id",
            start_time.desc(),
            postgresql_include=["trace_id", "organization_id"],
            postgresql_where=text("is_root IS TRUE AND deleted_at IS NULL"),
        ),
        # The traces list's endpoint and agent filters compare these as text. Under RLS the
        # planner can't use the GIN index on attributes for them.
        Index(
            "ix_trace_endpoint_id",
            text(f"(attributes ->> '{ENDPOINT_ID_SPAN_ATTRIBUTE}')"),
            "project_id",
            postgresql_where=text(f"(attributes ->> '{ENDPOINT_ID_SPAN_ATTRIBUTE}') IS NOT NULL"),
        ),
        Index(
            "ix_trace_agent_name",
            text(f"(attributes ->> '{AISpanAttributes.AGENT_NAME}')"),
            "project_id",
            postgresql_where=text(f"(attributes ->> '{AISpanAttributes.AGENT_NAME}') IS NOT NULL"),
        ),
        Index(
            "idx_trace_metrics_unprocessed",
            "created_at",
            postgresql_where=(trace_metrics_processed_at.is_(None)),
        ),
        CheckConstraint(
            "execution IN ('not_run','running','ok','error','cancelled')",
            name="ck_trace_execution",
        ),
        CheckConstraint(
            "verdict IS NULL OR verdict IN ('pass','fail','inconclusive')",
            name="ck_trace_verdict",
        ),
        # The invariant the model exists to express: a verdict means
        # something only once evaluation succeeded. See app/outcomes.py.
        CheckConstraint(
            "(execution = 'ok') = (verdict IS NOT NULL)",
            name="ck_trace_verdict_requires_ok",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<Trace(id={self.id}, trace_id={self.trace_id}, "
            f"span_name={self.span_name}, duration={self.duration_ms}ms)>"
        )

    @property
    def operation_type(self) -> str | None:
        """Extract operation type from attributes."""
        return self.attributes.get(AISpanAttributes.OPERATION_TYPE)

    @property
    def model_name(self) -> str | None:
        """Extract model name from attributes."""
        return self.attributes.get(AISpanAttributes.MODEL_NAME)

    def to_searchable_text(self) -> str:
        """
        Generate searchable text from trace fields for embeddings and full-text search.
        Extracts span info, status, and relevant AI attributes (excluding system prompts).
        """
        content = [
            self.span_name,
            self.status_code,
            self.status_message,
            self.operation_type,
            self.model_name,
        ]

        if self.attributes and isinstance(self.attributes, dict):
            # Extract common prompt/completion/tool attributes if present
            for key, value in self.attributes.items():
                key_lower = key.lower()

                # Exclude system prompts/messages
                if "system" in key_lower:
                    continue

                if any(
                    term in key_lower
                    for term in [
                        "prompt",
                        "completion",
                        "message",
                        "content",
                        "tool",
                        "function",
                        "call",
                    ]
                ):
                    content.append(str(value))

        return " ".join(filter(None, content)).strip()
