"""
Rhesis Entities Module.

This module providess the entity classes for interacting with the Rhesis API.
"""

from dotenv import load_dotenv

from rhesis.sdk.entities.annotation import AnnotatableEntity, Annotation, Annotations, Verdict
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity
from rhesis.sdk.entities.category import Categories, Category
from rhesis.sdk.entities.endpoint import Endpoint, Endpoints
from rhesis.sdk.entities.experiment import Experiment, Experiments
from rhesis.sdk.entities.file import File
from rhesis.sdk.entities.insights import Insights
from rhesis.sdk.entities.metric_result import (
    ResultLevel,
    ResultSource,
    ResultVerdict,
    StoredMetricResult,
    StoredMetricResults,
)
from rhesis.sdk.entities.model import Model, Models
from rhesis.sdk.entities.project import Project, Projects
from rhesis.sdk.entities.prompt import Prompt, Prompts
from rhesis.sdk.entities.requirement import Requirement, Requirements
from rhesis.sdk.entities.saved_target import SavedTarget, SavedTargets
from rhesis.sdk.entities.status import Status, Statuses
from rhesis.sdk.entities.test import Test, Tests
from rhesis.sdk.entities.test_result import TestResult, TestResults
from rhesis.sdk.entities.test_run import RunStatus, TestRun, TestRuns
from rhesis.sdk.entities.test_run_schedule import (
    Notify,
    ScheduleStatus,
    TestRunSchedule,
    TestRunSchedules,
)
from rhesis.sdk.entities.test_set import TagMatch, TestSet, TestSets, TestTag
from rhesis.sdk.entities.topic import Topic, Topics
from rhesis.sdk.entities.trace import ConversationTurn, Span, Spans, Trace, TraceRescore, Traces

__all__ = [
    "AnnotatableEntity",
    "Annotation",
    "Annotations",
    "Verdict",
    "BaseEntity",
    "BaseCollection",
    "Endpoint",
    "Endpoints",
    "Experiment",
    "Experiments",
    "File",
    "Insights",
    "StoredMetricResult",
    "StoredMetricResults",
    "ResultLevel",
    "ResultSource",
    "ResultVerdict",
    "Requirement",
    "Requirements",
    "SavedTarget",
    "SavedTargets",
    "ConversationTurn",
    "Span",
    "Spans",
    "Trace",
    "Traces",
    "TraceRescore",
    "Category",
    "Categories",
    "Model",
    "Models",
    "Project",
    "Projects",
    "Prompt",
    "Prompts",
    "Status",
    "Statuses",
    "Test",
    "Tests",
    "TestResult",
    "TestResults",
    "RunStatus",
    "TestRun",
    "TestRuns",
    "TestRunSchedule",
    "TestRunSchedules",
    "ScheduleStatus",
    "Notify",
    "TestSet",
    "TestSets",
    "TagMatch",
    "TestTag",
    "Topic",
    "Topics",
]
