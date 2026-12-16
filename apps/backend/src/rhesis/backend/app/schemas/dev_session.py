"""Answers about the group of work a call belongs to, sized for an agent's context."""

from typing import List

from pydantic import UUID4, BaseModel, Field


class StartedProject(BaseModel):
    id: UUID4
    name: str
    created: bool = Field(False, description="Made for this repository by this call")


class Problem(BaseModel):
    code: str
    message: str
    fix: str


class InstanceState(BaseModel):
    kind: str
    model_ready: bool
    problems: List[Problem] = Field(default_factory=list)


class WorkContext(BaseModel):
    """Where this checkout's work goes: the project, the branch it is grouped by, and the
    environment its agent must register in."""

    project: StartedProject
    branch: str
    title: str
    environment: str = Field(description="Where this checkout's agent must register")
    instance: InstanceState


class Discarded(BaseModel):
    """What a discard deleted, by type. The next call on this branch starts afresh."""

    branch: str
    deleted: dict[str, int] = Field(default_factory=dict)
