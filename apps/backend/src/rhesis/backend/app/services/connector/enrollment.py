"""Give a local agent its project key without the key passing through a coding agent.

The coding agent asks for a short one-use code and runs ``rhesis connect --code``;
the CLI redeems the code here and writes the key straight into the agent's ``.env``.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import Permission, get_all_capabilities
from rhesis.backend.app.auth.principal import AuthKind, Principal
from rhesis.backend.app.auth.used_token_store import consume_one_use, store_one_use
from rhesis.backend.app.crud import oauth_grant as grant_crud
from rhesis.backend.app.crud import token as token_crud
from rhesis.backend.app.crud.oauth_grant import grant_issued_for
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.user import User

ENROLLMENT_TTL_SECONDS = 600
ENV_KEYS = ("RHESIS_API_KEY", "RHESIS_BASE_URL", "RHESIS_PROJECT_ID")
_PREFIX = "connector_enrollment:"
# No 0/O or 1/I, so a code read aloud or retyped survives.
_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_CODE_LENGTH = 8


class EnrollmentError(Exception):
    def __init__(self, code: str, message: str, fix: str):
        super().__init__(message)
        self.detail = {"code": code, "message": message, "fix": fix}


@dataclass(frozen=True)
class Enrollment:
    code: str
    expires_in_s: int

    @property
    def command(self) -> str:
        return f"uvx --python 3.12 --from rhesis-sdk rhesis connect --code {self.code}"


def _new_code() -> str:
    chars = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_LENGTH))
    return f"RH-{chars[:4]}-{chars[4:]}"


def normalise_code(raw: str) -> str:
    chars = "".join(c for c in (raw or "").upper() if c.isalnum())
    if chars.startswith("RH"):
        chars = chars[2:]
    return f"RH-{chars[:4]}-{chars[4:]}" if len(chars) == _CODE_LENGTH else ""


def token_scopes(principal: Principal) -> Optional[list[str]]:
    """A scoped credential can only enroll an agent no wider than itself."""
    if principal.kind == AuthKind.TOKEN and principal.scopes is not None:
        return sorted(principal.scopes)
    return None


async def create(
    user: User, project: Project, scopes: Optional[list[str]], grant_id: Optional[str] = None
) -> Enrollment:
    """``grant_id``: the browser sign-in asking, so revoking it revokes the agent's key too."""
    code = _new_code()
    payload = {
        "user_id": str(user.id),
        "organization_id": str(user.organization_id),
        "project_id": str(project.id),
        "project_name": project.name,
        "scopes": scopes,
        "grant_id": grant_id,
    }
    await store_one_use(_PREFIX, code, payload, ENROLLMENT_TTL_SECONDS)
    return Enrollment(code=code, expires_in_s=ENROLLMENT_TTL_SECONDS)


async def claim(raw_code: str) -> dict:
    code = normalise_code(raw_code)
    payload = await consume_one_use(_PREFIX, code) if code else None
    if payload is None:
        raise EnrollmentError(
            "enrollment_invalid",
            "This code is unknown, used or expired.",
            "Ask your coding agent for a new code (connect_agent), then run rhesis connect again.",
        )
    return payload


def _grant_active(db: Session, grant_id: str, user_id) -> bool:
    try:
        grant = grant_crud.get_grant(db, uuid.UUID(grant_id))
    except ValueError:
        return False
    return grant is not None and grant.is_active and grant.user_id == user_id


#: An agent key can't make keys, so none outlives the sign-in or key that enrolled it.
_AGENT_KEY_WITHOUT = frozenset(
    {Permission.Token.CREATE.value, Permission.Token.UPDATE.value, Permission.Token.MANAGE.value}
)


def _agent_scopes(scopes: Optional[list[str]]) -> list[str]:
    granted = set(scopes) if scopes is not None else set(get_all_capabilities())
    return sorted(granted - _AGENT_KEY_WITHOUT)


def mint_agent_key(db: Session, payload: dict) -> dict:
    """The project-bound key for the agent process, returned once."""
    user = db.query(User).filter(User.id == uuid.UUID(payload["user_id"])).first()
    if (
        user is None
        or user.is_active is False
        or str(user.organization_id) != payload["organization_id"]
    ):
        raise EnrollmentError(
            "enrollment_invalid",
            "The person who asked for this code can no longer add agents.",
            "Ask your coding agent for a new code.",
        )
    grant_id = payload.get("grant_id")
    if grant_id and not _grant_active(db, grant_id, user.id):
        raise EnrollmentError(
            "enrollment_invalid",
            "The app that asked for this code was signed out.",
            "Sign in again, then ask your coding agent for a new code.",
        )
    value = token_crud.mint_api_token(
        db,
        user,
        f"Agent in {payload['project_name']}",
        project_id=uuid.UUID(payload["project_id"]),
        scopes=_agent_scopes(payload.get("scopes")),
        issued_for=grant_issued_for(grant_id) if grant_id else None,
    )
    return {
        "api_key": value,
        "project_id": payload["project_id"],
        "project_name": payload["project_name"],
    }
