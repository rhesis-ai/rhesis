"""Read-only SQLAlchemy models mapped to PostgreSQL stats views.

These models back v_test_run_stats, v_test_result_stats, v_metric_stats and
v_test_stats, last redefined by migrations c47fd570587b and f1a7c3e9d2b5. They
are intentionally thin -- all join and classification logic lives in the view DDL.

impact_* and requirement_parent_* come from the test's requirement and are NULL
when it has no impact or no parent.

The views are security_invoker: the underlying tables' RLS applies to the
caller, so read them from a session with the request scope GUCs bound.
"""

from typing import ClassVar

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String
from sqlalchemy.dialects.postgresql import JSONB

from rhesis.backend.app.models.audit_policy import NOT_AUDITED

from .base import Base
from .guid import GUID


class TestRunStatsView(Base):
    __tablename__ = "v_test_run_stats"
    __audit__ = NOT_AUDITED  # read-only view
    __table_args__: ClassVar[dict] = {"info": {"is_view": True}}

    test_run_id = Column(GUID(), primary_key=True)
    organization_id = Column(GUID())
    created_at = Column(DateTime(timezone=True))
    user_id = Column(GUID())
    status_id = Column(GUID())
    status_name = Column(String)
    # The run's own completion from its status, not its tests' verdicts.
    result = Column(String)
    test_set_id = Column(GUID())
    endpoint_id = Column(GUID())
    test_set_name = Column(String)
    endpoint_name = Column(String)
    executor_name = Column(String)
    # Milliseconds from start to finish; NULL for runs that never started or are running.
    duration_ms = Column(Float)

    # Suppress Base defaults that don't apply to views
    id = None
    nano_id = None
    updated_at = None
    deleted_at = None


class MetricStatsView(Base):
    """Backs v_metric_stats -- one row per stored metric result (the ``metric`` rows of
    metric_result), from test results and production traces alike; last redefined by
    80adc3d3a157. effective_success is each metric's own recorded verdict (automated, or
    corrected by a review that targeted that specific metric); automated_success is the
    pre-review value. Production rows have no test, requirement or run columns.
    """

    __tablename__ = "v_metric_stats"
    __audit__ = NOT_AUDITED  # read-only view
    __table_args__: ClassVar[dict] = {"info": {"is_view": True}}

    metric_result_id = Column(GUID(), primary_key=True)
    test_result_id = Column(GUID())
    organization_id = Column(GUID())
    project_id = Column(GUID())
    test_run_id = Column(GUID())
    test_id = Column(GUID())
    requirement_id = Column(GUID())
    created_at = Column(DateTime(timezone=True))
    metric_name = Column(String)
    metric_id = Column(GUID())
    # "test" or "trace" (production), and the target's kind ("turn", "tool_call"...).
    source = Column(String)
    target = Column(String)
    not_applicable = Column(Boolean)
    errored = Column(Boolean)
    environment = Column(String)
    has_override = Column(Boolean)
    automated_success = Column(Boolean)
    effective_success = Column(Boolean)
    topic_id = Column(GUID())
    category_id = Column(GUID())
    requirement_name = Column(String)
    topic_name = Column(String)
    category_name = Column(String)
    test_run_name = Column(String)
    test_set_id = Column(GUID())
    test_set_name = Column(String)
    endpoint_id = Column(GUID())
    endpoint_name = Column(String)
    # NULL for categorical scores, so averages only see numbers.
    score = Column(Float)
    impact_id = Column(GUID())
    impact_name = Column(String)
    requirement_parent_id = Column(GUID())
    requirement_parent_name = Column(String)

    # Suppress Base defaults that don't apply to views
    id = None
    nano_id = None
    updated_at = None
    deleted_at = None


class MetricUnitStatsView(Base):
    """Backs v_metric_unit_stats -- one row per unit a per-unit metric judged (a span or a
    turn), from test results and production traces; created by 80adc3d3a157."""

    __tablename__ = "v_metric_unit_stats"
    __audit__ = NOT_AUDITED  # read-only view
    __table_args__: ClassVar[dict] = {"info": {"is_view": True}}

    metric_result_id = Column(GUID(), primary_key=True)
    organization_id = Column(GUID())
    project_id = Column(GUID())
    source = Column(String)
    metric_id = Column(GUID())
    metric_name = Column(String)
    target = Column(String)
    span_kind = Column(String)
    span_name = Column(String)
    agent_name = Column(String)
    is_successful = Column(Boolean)
    not_applicable = Column(Boolean)
    score = Column(Float)
    test_result_id = Column(GUID())
    test_id = Column(GUID())
    test_run_id = Column(GUID())
    test_run_name = Column(String)
    test_set_id = Column(GUID())
    test_set_name = Column(String)
    endpoint_id = Column(GUID())
    endpoint_name = Column(String)
    environment = Column(String)
    trace_id = Column(String)
    unit_span_id = Column(String)
    occurred_at = Column(DateTime(timezone=True))

    # Suppress Base defaults that don't apply to views
    id = None
    nano_id = None
    updated_at = None
    deleted_at = None


class TestStatsView(Base):
    """Backs v_test_stats -- one row per test, created by alembic migration
    90104949ab99. Unlike v_test_result_stats/v_metric_stats (anchored on
    test_result, so a test with zero results is structurally invisible),
    this view is anchored on test and LEFT JOINs an aggregate of its
    test_result rows, so unrun tests surface with run_count=0/is_unrun=True.
    """

    __tablename__ = "v_test_stats"
    __audit__ = NOT_AUDITED  # read-only view
    __table_args__: ClassVar[dict] = {"info": {"is_view": True}}

    test_id = Column(GUID(), primary_key=True)
    organization_id = Column(GUID())
    requirement_id = Column(GUID())
    category_id = Column(GUID())
    topic_id = Column(GUID())
    test_type_id = Column(GUID())
    test_user_id = Column(GUID())
    assignee_id = Column(GUID())
    owner_id = Column(GUID())
    prompt_id = Column(GUID())
    priority = Column(Integer)
    test_status_id = Column(GUID())
    requirement_name = Column(String)
    category_name = Column(String)
    topic_name = Column(String)
    created_at = Column(DateTime(timezone=True))
    run_count = Column(Integer)
    passed_count = Column(Integer)
    failed_count = Column(Integer)
    pending_count = Column(Integer)
    error_count = Column(Integer)
    is_unrun = Column(Boolean)
    last_run_at = Column(DateTime(timezone=True))
    impact_id = Column(GUID())
    impact_name = Column(String)
    requirement_parent_id = Column(GUID())
    requirement_parent_name = Column(String)

    # Suppress Base defaults that don't apply to views
    id = None
    nano_id = None
    updated_at = None
    deleted_at = None


class TestResultStatsView(Base):
    __tablename__ = "v_test_result_stats"
    __audit__ = NOT_AUDITED  # read-only view
    __table_args__: ClassVar[dict] = {"info": {"is_view": True}}

    test_result_id = Column(GUID(), primary_key=True)
    organization_id = Column(GUID())
    created_at = Column(DateTime(timezone=True))
    test_run_id = Column(GUID())
    test_id = Column(GUID())
    test_metrics = Column(JSONB)
    status_name = Column(String)
    result = Column(String)
    result_status_id = Column(GUID())
    test_status_id = Column(GUID())
    requirement_id = Column(GUID())
    category_id = Column(GUID())
    topic_id = Column(GUID())
    test_user_id = Column(GUID())
    assignee_id = Column(GUID())
    owner_id = Column(GUID())
    prompt_id = Column(GUID())
    priority = Column(Integer)
    test_type_id = Column(GUID())
    requirement_name = Column(String)
    category_name = Column(String)
    topic_name = Column(String)
    run_id = Column(GUID())
    test_run_name = Column(String)
    test_run_created_at = Column(DateTime(timezone=True))
    test_set_id = Column(GUID())
    test_set_name = Column(String)
    endpoint_id = Column(GUID())
    endpoint_name = Column(String)
    executor_id = Column(GUID())
    executor_name = Column(String)
    impact_id = Column(GUID())
    impact_name = Column(String)
    requirement_parent_id = Column(GUID())
    requirement_parent_name = Column(String)

    # Suppress Base defaults that don't apply to views
    id = None
    nano_id = None
    updated_at = None
    deleted_at = None
