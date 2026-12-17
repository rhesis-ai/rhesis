from typing import Any, Optional, Union

from fastapi import HTTPException

from rhesis.backend.app.constants import DevRunError, DevWorkError


class DevWorkProblem(Exception):
    """An error a dev work route returns as ``{"code", "message", "fix"}``."""

    def __init__(
        self,
        status_code: int,
        code: Union[DevWorkError, DevRunError],
        message: str,
        fix: str,
        extra: Optional[dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.fix = fix
        self.extra = extra or {}

    def detail(self) -> dict[str, Any]:
        return {"code": self.code.value, "message": self.message, "fix": self.fix, **self.extra}

    def http(self) -> HTTPException:
        return HTTPException(status_code=self.status_code, detail=self.detail())


def work_ended(status: str) -> DevWorkProblem:
    return DevWorkProblem(
        409,
        DevWorkError.WORK_ENDED,
        f"This branch's work was {status}.",
        "Call again: the next call on this branch starts afresh.",
    )
