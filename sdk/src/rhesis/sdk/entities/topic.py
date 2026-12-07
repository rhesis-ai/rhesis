from typing import ClassVar, List, Optional

from pydantic import Field

from rhesis.sdk.clients import Endpoints
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity

ENDPOINT = Endpoints.TOPICS


class Topic(BaseEntity):
    endpoint: ClassVar[Endpoints] = ENDPOINT
    name: str
    """The path for display: "Harmful › Jailbreak"."""
    levels: List[str] = Field(default_factory=list)
    """The path as stored: ["Harmful", "Jailbreak"]."""
    description: str
    id: Optional[str] = None


class Topics(BaseCollection):
    endpoint = ENDPOINT
    entity_class = Topic
