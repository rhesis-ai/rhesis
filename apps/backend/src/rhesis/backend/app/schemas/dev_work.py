"""Answers about the group of work a call belongs to."""

from pydantic import BaseModel, Field


class Discarded(BaseModel):
    """What a discard deleted (or would delete, in a preview), and kept because something
    outside the work uses it, by type."""

    branch: str
    deleted: dict[str, int] = Field(default_factory=dict)
    kept: dict[str, int] = Field(default_factory=dict)
