# Import base classes first
# Import remaining models
from .activity_log import ActivityLog
from .annotation import Annotation
from .architect import ArchitectMessage, ArchitectSession
from .base import Base
from .category import Category
from .chunk import Chunk
from .code_version import AgentSurface, CodeVersion
from .comment import Comment
from .dev_session import DevSession, DevSessionEvent, DevSessionItem
from .embedding import Embedding
from .endpoint import Endpoint
from .execution_trace import ExecutionTrace
from .experiment import Experiment
from .file import File
from .guid import GUID
from .job import Job
from .metric import Metric, behavior_metric_association, requirement_metric_association
from .metric_result import MetricResult
from .mixins import ProjectMixin, TagsMixin
from .model import Model
from .notification import Notification
from .oauth_grant import OAuthGrant
from .organization import Organization

# Import models with dependencies
from .probe_read import ProbeRead
from .project import Project
from .project_membership import ProjectMembership
from .prompt import Prompt
from .prompt_template import PromptTemplate
from .refresh_token import RefreshToken
from .report import (
    Report,
    ReportResult,
    report_requirement_association,
    report_test_run_association,
)
from .requirement import Requirement, requirement_source_association
from .run_comparison import RunComparison
from .saved_target import SavedTarget
from .source import Source

# Import stats view models
from .stats_views import (
    MetricStatsView,
    MetricUnitStatsView,
    TestResultStatsView,
    TestRunStatsView,
)

# Import models without dependencies first
from .status import Status
from .subscription import Subscription, SubscriptionPlan
from .tag import Tag, TaggedItem
from .task import Task
from .test import Test, test_test_set_association
from .test_configuration import TestConfiguration
from .test_result import TestResult
from .test_run import TestRun
from .test_set import TestSet, test_set_metric_association
from .token import Token
from .tool import Tool
from .topic import Topic
from .trace import Trace
from .trace_usage import TraceUsage
from .type_lookup import TypeLookup
from .usage import Usage
from .user import User

# Frozen migration b857edcac3c0 references models.Behavior by name.
Behavior = Requirement

# This line ensures all models are registered with Base
__all__ = [
    "Base",
    "ActivityLog",
    "Annotation",
    "ArchitectSession",
    "ArchitectMessage",
    "Behavior",
    "Requirement",
    "TestSet",
    "Category",
    "Chunk",
    "Comment",
    "CodeVersion",
    "AgentSurface",
    "DevSession",
    "DevSessionEvent",
    "DevSessionItem",
    "Embedding",
    "Endpoint",
    "Experiment",
    "File",
    "GUID",
    "Job",
    "MetricResult",
    "Metric",
    "Model",
    "Notification",
    "PromptTemplate",
    "Prompt",
    "TestConfiguration",
    "TestResult",
    "TestSet",
    "User",
    "Subscription",
    "SubscriptionPlan",
    "Status",
    "Source",
    "Topic",
    "TestRun",
    "TypeLookup",
    "Tag",
    "TaggedItem",
    "TagsMixin",
    "ProjectMixin",
    "Token",
    "OAuthGrant",
    "RefreshToken",
    "RunComparison",
    "Report",
    "SavedTarget",
    "ReportResult",
    "Organization",
    "ProbeRead",
    "Project",
    "ProjectMembership",
    "Task",
    "Test",
    "Tool",
    "Trace",
    "TraceUsage",
    "ExecutionTrace",
    "behavior_metric_association",
    "requirement_metric_association",
    "requirement_source_association",
    "report_requirement_association",
    "report_test_run_association",
    "test_test_set_association",
    "test_set_metric_association",
    "TestRunStatsView",
    "TestResultStatsView",
    "MetricStatsView",
    "MetricUnitStatsView",
    "Usage",
]

# Set up soft delete event listener
from .soft_delete_events import setup_soft_delete_listener  # noqa: E402

setup_soft_delete_listener()

# Set up ambient scope event listeners (auto-filter + auto-stamp)
from .scope_events import setup_scope_listeners  # noqa: E402

setup_scope_listeners()

# Audit change capture, after the scope listeners so statements carry the tenant filter
from rhesis.backend.app.models.audit_capture import setup_audit_listeners  # noqa: E402

setup_audit_listeners()

# Batched comment/task/file counts for CountsMixin rows
from rhesis.backend.app.models.entity_counts import setup_entity_counts_listeners  # noqa: E402

setup_entity_counts_listeners()
