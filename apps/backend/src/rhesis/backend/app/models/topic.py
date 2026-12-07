import re
from typing import List, Optional, Sequence, Union

from sqlalchemy import Column, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import relationship, validates

from rhesis.backend.app.models.audit_policy import AuditPolicy

from .base import Base
from .guid import GUID
from .mixins import OrganizationAndUserMixin, ProjectMixin

TOPIC_SEPARATOR = " › "
# A typed path splits on "›" or " > " only; "/" can be part of a level's name.
_LEVEL_BREAK = re.compile(r"›|\s+>\s+")


def topic_levels(path: Union[str, Sequence[str], None]) -> List[str]:
    """A topic path, typed or as a list, as its levels."""
    items = [path] if isinstance(path, str) else (path or [])
    # A list item is split too, so a list and its display name give the same levels.
    parts = [part for item in items for part in _LEVEL_BREAK.split(item)]
    return [part.strip() for part in parts if part.strip()]


def topic_name(path: Union[str, Sequence[str], None]) -> Optional[str]:
    """A topic path's display form, the name it is stored and looked up by."""
    return TOPIC_SEPARATOR.join(topic_levels(path)) or None


class Topic(Base, ProjectMixin, OrganizationAndUserMixin):
    __tablename__ = "topic"
    __audit__ = AuditPolicy(plain=("description",))
    __table_args__ = (Index("ix_topic_org_created", "organization_id", "created_at"),)
    name = Column(String)
    levels = Column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    description = Column(Text)
    entity_type_id = Column(GUID(), ForeignKey("type_lookup.id"))
    status_id = Column(GUID(), ForeignKey("status.id"))
    status = relationship("Status", back_populates="topics")
    prompt_templates = relationship("PromptTemplate", back_populates="topic")
    prompts = relationship("Prompt", back_populates="topic")
    entity_type = relationship("TypeLookup", back_populates="topics")
    tests = relationship("Test", back_populates="topic")

    @validates("name")
    def _store_levels(self, _key, name):
        self.levels = topic_levels(name)
        return topic_name(name)
