"""Trying a metric's code on recent traces, and having it written."""

from typing import Any, Dict, List, Optional, Union

from pydantic import UUID4, BaseModel, Field

#: The longest description code is written from.
CODE_DESCRIPTION_MAX_LENGTH = 2000
#: Units a try runs the code on.
TRY_UNITS = 5


class _CodeOnTraces(BaseModel):
    project_id: UUID4
    target: Union[Dict[str, Any], str] = "turn"
    """What the code scores, as a metric's ``config.target`` holds it, or a preset's name."""


class CodeTryRequest(_CodeOnTraces):
    """Body of POST /metrics/code/try."""

    code: str


class CodeError(BaseModel):
    type: Optional[str] = None
    message: Optional[str] = None
    line: Optional[int] = None
    """The line of the user's code, from 1."""


class CodeTryRow(BaseModel):
    """What the code did on one unit."""

    trace_id: Optional[str] = None
    """None for the built-in example."""
    input: Optional[str] = None
    output: Optional[str] = None
    is_successful: Optional[bool] = None
    """None when the code failed."""
    reason: Optional[str] = None
    details: Optional[Dict[str, Any]] = None
    stdout: str = ""
    error: Optional[CodeError] = None
    duration_ms: Optional[float] = None


class CodeTryResult(BaseModel):
    rows: List[CodeTryRow]
    example: bool = False
    """No recent trace has what the target picks, so the code ran on a built-in example."""


class CodeGenerateRequest(_CodeOnTraces):
    """Body of POST /metrics/code/generate."""

    description: str = Field(..., min_length=1, max_length=CODE_DESCRIPTION_MAX_LENGTH)
    """What the code should check, or what to change in ``current_code``."""
    current_code: Optional[str] = Field(default=None, max_length=20_000)
    error: Optional[str] = Field(default=None, max_length=4_000)
    """The error ``current_code`` gave, to fix."""


class CodeGenerated(BaseModel):
    code: str
    explanation: str
