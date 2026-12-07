from typing import List, Optional, Union

from pydantic import UUID4

from rhesis.backend.app.schemas.base import Base, ServerIdentity

# A typed path ("Harmful > Jailbreak") or its levels (["Harmful", "Jailbreak"]).
TopicPath = Union[str, List[str]]


# Topic schemas
class TopicBase(Base):
    name: str
    description: Optional[str] = None
    entity_type_id: Optional[UUID4] = None
    status_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    user_id: Optional[UUID4] = None


class TopicCreate(TopicBase):
    name: TopicPath


class TopicUpdate(TopicBase):
    name: Optional[TopicPath] = None


class Topic(TopicBase, ServerIdentity):
    levels: List[str] = []


# No nested relationships are actually consumed by any caller (backend, frontend,
# or SDK) -- keep this flat rather than eager-loading data nobody reads.
class TopicDetail(Topic):
    id: UUID4
    name: Optional[str] = None
