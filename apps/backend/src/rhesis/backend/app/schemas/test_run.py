from datetime import datetime
from enum import Enum
from typing import Any, ClassVar, Dict, List, Optional

from pydantic import UUID4, BaseModel, ConfigDict, field_serializer

from rhesis.backend.app.auth.capabilities import ResourceType
from rhesis.backend.app.schemas.affordances import WithPermittedActions
from rhesis.backend.app.schemas.base import Base, BulkIds, ServerIdentity
from rhesis.backend.app.schemas.references import (
    ProjectReference,
    StatusReference,
)
from rhesis.backend.app.schemas.tag import TagRead
from rhesis.backend.app.schemas.user import UserReference
from rhesis.backend.app.services.run_config import RunConfigKey

#: The run_config keys SDK 0.23.1 reads from a run's attributes.
SDK_PARAMETER_KEYS = tuple(
    key.value
    for key in (
        RunConfigKey.PARAMETERS,
        RunConfigKey.PARAMETER_VERSION,
        RunConfigKey.PARAMETER_EXPERIMENT_ID,
        RunConfigKey.PARAMETER_SOURCE,
        RunConfigKey.PARAMETER_SOURCE_ENVIRONMENT,
        RunConfigKey.PARAMETER_EXPERIMENT_NAME,
    )
)


# TestRun schemas
class TestRunBase(Base):
    name: Optional[str] = None
    user_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    status_id: Optional[UUID4] = None
    attributes: Optional[dict] = None
    endpoint_id: Optional[UUID4] = None
    test_set_id: Optional[UUID4] = None
    schedule_id: Optional[UUID4] = None
    run_config: Optional[Dict[str, Any]] = None
    experiment_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None


class TestRunCreate(TestRunBase):
    # A run with no test set (a production re-score) names its project; others take the scope's.
    project_id: Optional[UUID4] = None


class TestRunUpdate(TestRunBase):
    user_id: Optional[UUID4] = None


class TestRun(TestRunBase, WithPermittedActions, ServerIdentity):
    """Full TestRun response with server-resolved object-level affordances.

    ``permitted_actions`` is populated automatically during serialization for
    the calling principal — see :class:`WithPermittedActions`.
    """

    __resource_type__: ClassVar[Optional[str]] = ResourceType.TEST_RUN
    # __owner_attr__ defaults to "user_id", which is the creator column on TestRun.

    # Response-only (not on TestRunBase): timestamps are server-owned.
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("attributes")
    def _without_metric_plan(self, attributes: Optional[dict]) -> Optional[dict]:
        # The worker's metric plan is internal and tens of KB per run; it stays in the database.
        if attributes and "metric_plan" in attributes:
            attributes = {key: value for key, value in attributes.items() if key != "metric_plan"}
        # Bridge until the release PR: SDK 0.23.1's experiment_summary reads these here.
        mirrored = {
            key: self.run_config[key]
            for key in SDK_PARAMETER_KEYS
            if self.run_config and key in self.run_config
        }
        return {**(attributes or {}), **mirrored} if mirrored else attributes


class TestRunBulkDeleteRequest(BaseModel):
    test_run_ids: BulkIds


class TestRunBulkDeleteResponse(BaseModel):
    deleted_ids: List[str]
    not_found_ids: List[str]
    forbidden_ids: List[str]


class TestRunComparisonRunsResponse(BaseModel):
    has_comparison_runs: bool


class EndpointReference(Base, ServerIdentity):
    id: UUID4
    name: Optional[str] = None
    description: Optional[str] = None
    user_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    status_id: Optional[UUID4] = None
    tags: Optional[List[TagRead]] = None
    project: Optional[ProjectReference] = None

    model_config = ConfigDict(from_attributes=True)


class TestSetReference(Base, ServerIdentity):
    id: UUID4
    name: Optional[str] = None
    user_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    status_id: Optional[UUID4] = None
    attributes: Optional[Dict[str, Any]] = None
    # Soft-delete filtering only applies to a query's root model, so a deleted test set
    # still arrives here with deleted_at set. Exposed so a caller holding the run can
    # check the test set still exists without a second GET /test_sets/{id}.
    deleted_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ScheduleReference(Base, ServerIdentity):
    id: UUID4
    name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class TestRunDetail(TestRun):
    id: UUID4
    project_id: Optional[UUID4] = None
    counts: Optional[Dict[str, Any]] = None
    tags: Optional[List[TagRead]] = None
    status: Optional[StatusReference] = None
    user: Optional[UserReference] = None
    endpoint: Optional[EndpointReference] = None
    test_set: Optional[TestSetReference] = None
    schedule: Optional[ScheduleReference] = None


class ParameterVersions(str, Enum):
    """Which experiment parameter versions a run started again uses."""

    RUN = "run"
    CURRENT = "current"


class RunAgainRequest(BaseModel):
    """Start a run, or a batch, again with the same settings."""

    failures_only: bool = False
    parameter_versions: ParameterVersions = ParameterVersions.RUN


class RunAgainOut(BaseModel):
    test_run_id: UUID4
    test_run_name: Optional[str] = None
    task_id: Optional[str] = None


class RescoreOut(RunAgainOut):
    #: The run whose traces the re-score judges again.
    source_run_id: UUID4


class BatchRunAgainOut(BaseModel):
    batch_id: str
    members: List[RunAgainOut]
