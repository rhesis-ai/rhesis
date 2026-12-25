"""One stored metric result: a metric's combined verdict, or one unit it judged.

The only store of verdicts, for test results and production traces alike. Rows are replaced,
never edited, by ``crud.metric_result.replace_results``; a reviewer's override is the one
update. Inconclusive is ``is_successful IS NULL AND NOT not_applicable``. A metric that
errored has no verdict and no score either; its ``reason`` and ``details.error`` say why.
"""

import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

from rhesis.backend.app.constants import MetricResultLevel, MetricResultSource
from rhesis.backend.app.models.audit_policy import NOT_AUDITED
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID

#: The metric part of a row's key: its id, else its name for a row without one.
RESULT_METRIC_KEY = text("COALESCE(metric_id, md5('metric:' || metric_name)::uuid)")

_SOURCES = ", ".join(f"'{source.value}'" for source in MetricResultSource)
_LEVELS = ", ".join(f"'{level.value}'" for level in MetricResultLevel)


class MetricResult(Base):
    __tablename__ = "metric_result"
    __audit__ = NOT_AUDITED  # high-volume results, written by evaluation

    # A plain primary key: Base's extra unique index on id and its nano_id cost an index
    # each on a table this size, and nothing looks these rows up by nano id. Redefining
    # id means repeating Base's Python-side default, which these rows need to batch.
    id = Column(
        GUID(),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    nano_id = None
    deleted_at = Column(DateTime(timezone=True), nullable=True)

    organization_id = Column(
        GUID(), ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
    )
    # Null for the rows of a test result outside any project, as the result itself is.
    project_id = Column(GUID(), ForeignKey("project.id", ondelete="CASCADE"), nullable=True)
    # A label for insights, "test" when the row belongs to a test result; nothing keys on it.
    source = Column(String, nullable=False)
    level = Column(String, nullable=False)

    # A project metric's id or a test metric's (which has no metric row), so no foreign key.
    # Null only for a posted result whose name matches no metric; the key then uses the name.
    metric_id = Column(GUID(), nullable=True)
    metric_name = Column(Text, nullable=False)
    target = Column(String, nullable=True)

    test_result_id = Column(GUID(), ForeignKey("test_result.id", ondelete="CASCADE"), nullable=True)
    test_run_id = Column(GUID(), ForeignKey("test_run.id", ondelete="CASCADE"), nullable=True)
    trace_id = Column(String(32), nullable=True)
    # Production only: the turn's root span, or null for a conversation-phase result.
    subject_span_id = Column(String(16), nullable=True)
    # The span row this result hangs off; its deletion takes the result with it.
    span_row_id = Column(GUID(), ForeignKey("trace.id", ondelete="CASCADE"), nullable=True)
    unit_span_id = Column(String(16), nullable=True)
    # A unit's place in the judged order (a turn's index for turns); null on metric rows.
    # Unique per metric and subject, unlike the span id, which a reported tool call lacks.
    unit_index = Column(SmallInteger, nullable=True)
    span_kind = Column(String, nullable=True)
    span_name = Column(Text, nullable=True)
    agent_name = Column(Text, nullable=True)

    is_successful = Column(Boolean, nullable=True)
    not_applicable = Column(Boolean, nullable=False, server_default="false", default=False)
    score = Column(Float, nullable=True)
    score_label = Column(Text, nullable=True)
    reason = Column(Text, nullable=True)
    # A rule's measured value and the value it was held to; stored, never filtered on.
    # none_as_null: a missing value is SQL NULL, not a JSON null.
    measured = Column(JSONB(none_as_null=True), nullable=True)
    expected = Column(JSONB(none_as_null=True), nullable=True)
    # The spans a judge reading the trace cited: [{index, span_id, kind, name}].
    relevant_spans = Column(JSONB(none_as_null=True), nullable=True)
    # The rest of the stored entry or unit (backend, threshold, error, a metric's own keys).
    details = Column(JSONB(none_as_null=True), nullable=True)
    automated_success = Column(Boolean, nullable=True)
    has_override = Column(Boolean, nullable=False, server_default="false", default=False)
    # Who overrode the verdict and what it was: {original_value, annotation_id, ...}.
    override = Column(JSONB(none_as_null=True), nullable=True)
    environment = Column(String, nullable=True)
    # When the evaluated thing happened; insights' date column.
    occurred_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        CheckConstraint(f"source IN ({_SOURCES})", name="ck_metric_result_source"),
        CheckConstraint(f"level IN ({_LEVELS})", name="ck_metric_result_level"),
        Index("ix_metric_result_project_occurred", "project_id", occurred_at.desc()),
        Index(
            "ix_metric_result_project_metric_occurred",
            "project_id",
            "metric_name",
            occurred_at.desc(),
        ),
        Index("ix_metric_result_project_trace", "project_id", "trace_id"),
        Index("ix_metric_result_test_result", "test_result_id"),
        Index("ix_metric_result_test_run", "test_run_id"),
        Index("ix_metric_result_span_row", "span_row_id"),
        Index(
            "uq_metric_result_key",
            "organization_id",
            "project_id",
            RESULT_METRIC_KEY,
            "test_run_id",
            "trace_id",
            "subject_span_id",
            "unit_index",
            # Settles the key for a result with no trace yet (results from before traces).
            "test_result_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )
