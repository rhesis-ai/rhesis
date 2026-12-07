from typing import Any, Optional, Union

from fastapi import HTTPException

from rhesis.backend.app.constants import DevRunError, DevSessionError


class DevSessionProblem(Exception):
    """An error a dev session route returns as ``{"code", "message", "fix"}``."""

    def __init__(
        self,
        status_code: int,
        code: Union[DevSessionError, DevRunError],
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


def session_not_found() -> DevSessionProblem:
    return DevSessionProblem(
        404,
        DevSessionError.SESSION_NOT_FOUND,
        "No session with this id in a project you belong to.",
        "Check the session_id, or start a new session with start_session.",
    )


def session_project_mismatch() -> DevSessionProblem:
    return DevSessionProblem(
        403,
        DevSessionError.SESSION_PROJECT_MISMATCH,
        "The session belongs to a different project than the one this call names.",
        "Drop the X-Project-Id header or the project setting, or use a session in that project.",
    )


def not_session_owner() -> DevSessionProblem:
    return DevSessionProblem(
        403,
        DevSessionError.NOT_SESSION_OWNER,
        "This session belongs to someone else, so you can't add to it.",
        "Start your own session with start_session.",
    )


def session_ended(status: str) -> DevSessionProblem:
    return DevSessionProblem(
        409,
        DevSessionError.SESSION_ENDED,
        f"This session has ended ({status}).",
        "Start a new session with start_session.",
    )
