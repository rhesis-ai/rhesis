from sqlalchemy import BigInteger, Column, Float, ForeignKey, String, UniqueConstraint, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import column_property

from rhesis.backend.app.models.audit_policy import NOT_AUDITED
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.trace import Trace


class TraceUsage(Base):
    """What one trace spent, kept so list views never re-read its spans.

    One row per trace, rewritten from the trace's spans whenever they change
    (``crud/trace_usage.refresh_trace_usage``). The figures are the ones the span
    rollup in ``crud/usage_sql.py`` produces, so reading this table and rolling up the
    spans give the same answer.
    """

    __tablename__ = "trace_usage"
    __audit__ = NOT_AUDITED  # derived from telemetry, rewritten on every ingest
    __table_args__ = (
        UniqueConstraint("organization_id", "trace_id", name="uq_trace_usage_org_trace"),
    )

    organization_id = Column(GUID(), nullable=False, index=True)
    project_id = Column(
        GUID(), ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trace_id = Column(String(32), nullable=False)
    test_run_id = Column(
        GUID(), ForeignKey("test_run.id", ondelete="SET NULL"), nullable=True, index=True
    )

    input_tokens = Column(BigInteger, nullable=False, server_default="0")
    output_tokens = Column(BigInteger, nullable=False, server_default="0")
    total_tokens = Column(BigInteger, nullable=False, server_default="0")
    input_cost_usd = Column(Float, nullable=False, server_default="0")
    output_cost_usd = Column(Float, nullable=False, server_default="0")
    # NULL when nothing on the trace could be priced; zero means it was priced at zero.
    total_cost_usd = Column(Float, nullable=True)
    # [model, provider] pairs; provider as reported, resolved when read.
    models = Column(JSONB, nullable=False, server_default="[]")
    # The trace's enrichment (costs breakdown, anomalies, metadata), stored once per trace
    # by ingest (crud/telemetry.store_trace_enrichment). NULL until enrichment has run.
    enriched_data = Column(JSONB, nullable=True)


# Each span reads its trace's enrichment from the trace's usage row, in SQL and in Python.
# Deferred: a list of spans loads it only where it is read, and readers take one span's.
Trace.enriched_data = column_property(
    select(TraceUsage.enriched_data)
    .where(
        TraceUsage.organization_id == Trace.organization_id,
        TraceUsage.trace_id == Trace.trace_id,
    )
    .correlate_except(TraceUsage)
    .scalar_subquery(),
    deferred=True,
)
