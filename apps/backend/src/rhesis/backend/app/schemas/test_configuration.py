from typing import Optional

from pydantic import UUID4, BaseModel, Field, field_validator

from rhesis.backend.app.constants import REPEATS_RENAMED
from rhesis.backend.app.schemas.base import Base, ServerIdentity


# TestConfiguration schemas
class TestConfigurationBase(Base):
    endpoint_id: UUID4
    category_id: Optional[UUID4] = None
    topic_id: Optional[UUID4] = None
    prompt_id: Optional[UUID4] = None
    test_set_id: Optional[UUID4] = None
    user_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    status_id: Optional[UUID4] = None
    attributes: Optional[dict] = None


class _RefusesTheOldName(BaseModel):
    """Says no to ``repeats`` in a request, which would otherwise play each test once."""

    @field_validator("attributes", check_fields=False)
    @classmethod
    def refuse_repeats(cls, v: Optional[dict]) -> Optional[dict]:
        if v and "repeats" in v:
            raise ValueError(REPEATS_RENAMED)
        return v


class TestConfigurationCreate(_RefusesTheOldName, TestConfigurationBase):
    pass


class TestConfigurationUpdate(_RefusesTheOldName, TestConfigurationBase):
    endpoint_id: Optional[UUID4] = None


class TestConfiguration(TestConfigurationBase, ServerIdentity):
    pass


class TestConfigurationDetail(TestConfiguration):
    # The factory-generated schema overrides endpoint_id to Optional (the
    # base schema declares it required) -- preserved here for parity.
    id: UUID4
    endpoint_id: Optional[UUID4] = None


class TestConfigurationExecutionRequest(BaseModel):
    """Request model for test configuration execution."""

    experiment_id: Optional[UUID4] = Field(
        default=None,
        description=(
            "When set (optionally with version / environment), intent is stored on the "
            "test configuration and resolved into a run snapshot at queue time."
        ),
    )
    version: Optional[str] = None
    environment: Optional[str] = None
