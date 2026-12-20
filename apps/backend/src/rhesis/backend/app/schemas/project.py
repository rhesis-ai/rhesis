import datetime
from typing import Any, Dict, List, Optional

from pydantic import UUID4, field_validator

from rhesis.backend.app.config.settings import get_job_limit_settings
from rhesis.backend.app.constants import ProjectAttributeKey
from rhesis.backend.app.schemas.base import Base, ServerIdentity
from rhesis.backend.app.schemas.tag import TagRead
from rhesis.backend.app.schemas.user import UserReference


# Project schemas
class ProjectBase(Base):
    name: str
    description: Optional[str] = None
    is_active: Optional[bool] = True
    user_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    icon: Optional[str] = None
    status_id: Optional[UUID4] = None
    attributes: Optional[Dict[str, Any]] = None


class ProjectWriteBase(ProjectBase):
    @field_validator("attributes")
    @classmethod
    def validate_evaluation_timeout(
        cls, attributes: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """Validate project-level evaluation timeout overrides."""
        if attributes is None:
            return attributes

        timeout = attributes.get(ProjectAttributeKey.EVALUATION_TIMEOUT.value)

        if timeout is None:
            return attributes

        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("Evaluation timeout must be a positive integer")

        maximum = get_job_limit_settings().max_evaluation_timeout

        if timeout > maximum:
            raise ValueError(
                f"Evaluation timeout must not exceed {maximum} seconds"
            )

        return attributes


class ProjectCreate(ProjectWriteBase):
    pass


class ProjectUpdate(ProjectWriteBase):
    name: Optional[str] = None


class Project(ProjectBase, ServerIdentity):
    id: UUID4
    created_at: Optional[datetime.datetime] = None
    updated_at: Optional[datetime.datetime] = None


# The detailed model with expanded relations. user/organization/status: unused, excluded.
class ProjectDetail(Project):
    name: Optional[str] = None
    tags: Optional[List[TagRead]] = None
    owner: Optional[UserReference] = None
