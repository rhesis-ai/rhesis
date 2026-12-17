from sqlalchemy import Boolean, Column, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB

from rhesis.backend.app.models.audit_policy import NOT_AUDITED
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.mixins import OrganizationMixin, ProjectMixin


class CodeVersion(Base, ProjectMixin, OrganizationMixin):
    """The state of the agent's code a run ran on: git sha plus each dirty file's hash.

    Stored once per fingerprint per project. Never holds file contents.
    """

    __tablename__ = "code_version"
    # Written by runs; the run is what the audit log records.
    __audit__ = NOT_AUDITED
    __table_args__ = (
        Index(
            "uq_code_version_project_fingerprint",
            "project_id",
            "fingerprint",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    fingerprint = Column(String(64), nullable=False)
    git_sha = Column(String(40), nullable=True)
    branch = Column(String(255), nullable=True)
    remote_key = Column(String(512), nullable=True)
    dirty = Column(Boolean, nullable=False, default=False)
    # [{"path", "status", "sha256"}]
    dirty_files = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    # Only ever moves from false or null to true.
    on_main = Column(Boolean, nullable=True)
    attributes = Column(JSONB, nullable=True)


class AgentSurface(Base, ProjectMixin, OrganizationMixin):
    """What the agent's models were sent in a run: system prompts, tools, model settings.

    Read from the run's own LLM spans and stored once per fingerprint per project.
    """

    __tablename__ = "agent_surface"
    __audit__ = NOT_AUDITED
    __table_args__ = (
        Index(
            "uq_agent_surface_project_fingerprint",
            "project_id",
            "fingerprint",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    fingerprint = Column(String(64), nullable=False)
    prompt_hash = Column(String(64), nullable=False)
    tools_hash = Column(String(64), nullable=False)
    model_hash = Column(String(64), nullable=False)
    # {"prompts": [{"agent", "text"}], "tools": [...], "models": [...]}
    content = Column(JSONB, nullable=False)
