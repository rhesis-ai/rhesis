"""Answers about the group of work a call belongs to."""

from pydantic import BaseModel, Field


class Discarded(BaseModel):
    """What a discard deleted, and kept because something outside the work uses it, by
    type. The next call on this branch starts afresh."""

    branch: str
    deleted: dict[str, int] = Field(default_factory=dict)
    kept: dict[str, int] = Field(default_factory=dict)
