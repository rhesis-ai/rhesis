from typing import Optional

from pydantic import BaseModel


class Prompt(BaseModel):
    """The question of a Single-Turn test in rhesis-sdk 0.24.0, kept so its scripts still run:
    ``Test(prompt=Prompt(content=..., expected_response=...))``. New code writes
    ``Test(input=..., expected_response=...)``."""

    content: Optional[str] = None
    language_code: Optional[str] = None
    expected_response: Optional[str] = None
