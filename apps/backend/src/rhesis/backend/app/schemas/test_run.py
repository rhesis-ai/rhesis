from datetime import datetime
from typing import Any, ClassVar, Dict, List, Optional

from pydantic import UUID4, BaseModel, ConfigDict, field_serializer

from rhesis.backend.app.auth.capabilities import ResourceType
from rhesis.backend.app.constants import RunOrigin
from rhesis.backend.app.schemas.affordances import WithPermittedActions
from rhesis.backend.app.schemas.base import Base, BulkIds, ServerIdentity
from rhesis.backend.app.schemas.references import (
    ProjectReference,
    StatusReference,
    TypeLookupReference,
)
from rhesis.backend.app.schemas.tag import TagRead
from rhesis.backend.app.schemas.user import UserReference


# TestRun schemas
class TestRunBase(Base):
    name: Optional[str] = None
    user_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    status_id: Optional[UUID4] = None
    attributes: Optional[dict] = None
    test_configuration_id: UUID4
    experiment_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None


class TestRunCreate(TestRunBase):
    pass


class TestRunUpdate(TestRunBase):
    user_id: Optional[UUID4] = None
    test_configuration_id: Optional[UUID4] = None
    pass


class TestRun(TestRunBase, WithPermittedActions, ServerIdentity):
    """Full TestRun response with server-resolved object-level affordances.

    ``permitted_actions`` is populated automatically during serialization for
    the calling principal — see :class:`WithPermittedActions`.
    """

    __resource_type__: ClassVar[Optional[str]] = ResourceType.TEST_RUN
    # __owner_attr__ defaults to "user_id", which is the creator column on TestRun.

    # Response-only (not on TestRunBase): the server sets these.
    origin: Optional[RunOrigin] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("attributes")
    def _without_metric_plan(self, attributes: Optional[dict]) -> Optional[dict]:
        # The worker's metric plan is internal and tens of KB per run; it stays in the database.
        if attributes and "metric_plan" in attributes:
            return {key: value for key, value in attributes.items() if key != "metric_plan"}
        return attributes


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
    test_set_type: Optional[TypeLookupReference] = None
    # Soft-delete filtering only applies to a query's root model, so a deleted test set
    # still arrives here with deleted_at set. Exposed so a caller holding the run can
    # check the test set still exists without a second GET /test_sets/{id}.
    deleted_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class TestConfigurationReference(Base, ServerIdentity):
    id: UUID4
    attributes: Optional[Dict[str, Any]] = None
    endpoint: Optional[EndpointReference] = None
    test_set: Optional[TestSetReference] = None

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("attributes")
    def _without_versions(self, attributes: Optional[dict]) -> Optional[dict]:
        # An id per test, repeated for every run of a list.
        if attributes and "versions" in attributes:
            return {key: value for key, value in attributes.items() if key != "versions"}
        return attributes


class DevWorkReference(Base):
    """The git branch a development run was started on."""

    branch: str

    model_config = ConfigDict(from_attributes=True)


class TestRunDetail(TestRun):
    id: UUID4
    project_id: Optional[UUID4] = None
    dev_work: Optional[DevWorkReference] = None
    counts: Optional[Dict[str, Any]] = None
    tags: Optional[List[TagRead]] = None
    status: Optional[StatusReference] = None
    user: Optional[UserReference] = None
    test_configuration: Optional[TestConfigurationReference] = None
