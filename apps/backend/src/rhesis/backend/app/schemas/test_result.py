from datetime import datetime
from typing import Any, ClassVar, Dict, List, Optional

from pydantic import UUID4, ConfigDict, Field, field_validator

from rhesis.backend.app.auth.capabilities import ResourceType
from rhesis.backend.app.schemas.affordances import WithPermittedActions
from rhesis.backend.app.schemas.base import Base, ServerIdentity
from rhesis.backend.app.schemas.metric_result import MetricResultRead
from rhesis.backend.app.schemas.references import RequirementReference
from rhesis.backend.app.schemas.tag import TagRead


# TestResult schemas
class TestResultBase(Base):
    test_run_id: Optional[UUID4] = None
    test_id: Optional[UUID4] = None
    status_id: Optional[UUID4] = None
    # Source of truth for aggregation -- see app/outcomes.py.
    #
    # ``execution`` defaults to "not_run" rather than None: create_item's
    # full model_dump() (not exclude_unset) means an un-set field is still
    # written as an explicit value, and the column is NOT NULL. A create
    # call site that doesn't set this explicitly is wrong (it should -- see
    # jobs/execution/executors/results.py for the pattern), but it must
    # fail safe as "never ran" rather than raise IntegrityError on every
    # untouched write path.
    execution: str = "not_run"
    verdict: Optional[str] = None
    # Input: stored as metric_result rows. Output: rebuilt from them.
    test_metrics: Optional[Dict[str, Any]] = None
    # The test as it ran (``rhesis.sdk.spec.TestSpec``).
    test_spec: Optional[Dict[str, Any]] = None
    # What the run recorded (``rhesis.sdk.spec.TestOutput``).
    test_output: Optional[Dict[str, Any]] = None
    user_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None


class _SpecChecked(TestResultBase):
    @field_validator("test_spec")
    @classmethod
    def _valid_spec(cls, value: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if value is None:
            return None
        # Lazy: the migration chain check imports schemas without the SDK installed.
        from rhesis.sdk.spec import TestSpec

        return TestSpec.model_validate(value).model_dump(mode="json", exclude_none=True)

    @field_validator("test_output")
    @classmethod
    def _valid_output(cls, value: Any) -> Optional[Dict[str, Any]]:
        if value is None:
            return None
        from rhesis.sdk.spec import TestOutput

        return TestOutput.model_validate(value).dumped()


class TestResultCreate(_SpecChecked):
    # Only on create: an update's full dump would otherwise reset it to 0.
    repeat_index: int = 0


class TestResultUpdate(_SpecChecked):
    pass


class TestResult(TestResultBase, WithPermittedActions, ServerIdentity):
    """Full TestResult response with server-resolved object-level affordances.

    ``permitted_actions`` is populated automatically during serialization for
    the calling principal -- see :class:`WithPermittedActions`.
    """

    __resource_type__: ClassVar[Optional[str]] = ResourceType.TEST_RESULT

    created_at: datetime
    updated_at: datetime
    repeat_index: int = 0
    last_annotation: Optional[Dict[str, Any]] = None
    matches_annotation: bool = False
    annotation_summary: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(from_attributes=True)


class TestReference(Base, ServerIdentity):
    id: UUID4
    requirement: Optional[RequirementReference] = None

    model_config = ConfigDict(from_attributes=True)


class TestRunReference(Base, ServerIdentity):
    id: UUID4
    name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class TestResultDetail(TestResult):
    id: UUID4
    tags: Optional[List[TagRead]] = None
    test: Optional[TestReference] = None
    test_run: Optional[TestRunReference] = None
    # TestResult carries CountsMixin but nothing serialized it, so the Tests tab's
    # comment/task filters (test.counts?.comments/.tasks) read an undefined field.
    # Declared here rather than on TestResult: the read paths that return this schema
    # eager-load comments/tasks/files (see crud/test_result.py), while the create/
    # update/delete routes return the base schema off a row with no eager loads, where
    # serializing counts would lazy-load all three relationships per response.
    counts: Optional[Dict[str, Any]] = None
    # The trace of the result's first root span, and its stored metric rows (one per
    # metric and per judged span or turn). Filled by the test result read routes.
    trace_id: Optional[str] = None
    metric_results: List[MetricResultRead] = Field(default_factory=list)
