from sqlalchemy import Column, ForeignKey, Index, String, Text
from sqlalchemy.orm import relationship

from rhesis.backend.app.models.audit_policy import AuditPolicy

from .base import Base
from .guid import GUID
from .mixins import OrganizationAndUserMixin, ProjectMixin


class Topic(Base, ProjectMixin, OrganizationAndUserMixin):
    __tablename__ = "topic"
    __audit__ = AuditPolicy(plain=("description",))
    __table_args__ = (Index("ix_topic_org_created", "organization_id", "created_at"),)
    name = Column(String)
    description = Column(Text)
    entity_type_id = Column(GUID(), ForeignKey("type_lookup.id"))
    status_id = Column(GUID(), ForeignKey("status.id"))
    status = relationship("Status", back_populates="topics")
    prompt_templates = relationship("PromptTemplate", back_populates="topic")
    prompts = relationship("Prompt", back_populates="topic")
    entity_type = relationship("TypeLookup", back_populates="topics")
    tests = relationship("Test", back_populates="topic")
