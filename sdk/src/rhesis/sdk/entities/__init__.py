"""
Rhesis Entities Module.

This module providess the entity classes for interacting with the Rhesis API.
"""

from dotenv import load_dotenv

from rhesis.sdk.entities.endpoint import Endpoint, Endpoints

from .annotation import AnnotatableEntity, Annotation, Annotations, Verdict
from .base_collection import BaseCollection
from .base_entity import BaseEntity
from .category import Categories, Category
from .experiment import Experiment, Experiments
from .file import File
from .insights import Insights
from .metric_result import (
    ResultLevel,
    ResultSource,
    ResultVerdict,
    StoredMetricResult,
    StoredMetricResults,
)
from .model import Model, Models
from .project import Project, Projects
from .prompt import Prompt, Prompts
from .requirement import Requirement, Requirements
from .status import Status, Statuses
from .test import Test, Tests
from .test_result import TestResult, TestResults
from .test_run import RunStatus, TestRun, TestRuns
from .test_set import TestSet, TestSets
from .topic import Topic, Topics
from .trace import ConversationTurn, Span, Spans, Trace, TraceRescore, Traces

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
    "TestSet",
    "TestSets",
    "Topic",
    "Topics",
]
